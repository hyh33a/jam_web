#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
MLU220资源监控数据桥接脚本
"""

import subprocess
import json
import requests
import time
import sys
import re
import socket
import logging
from datetime import datetime
from collections import deque

DJANGO_SERVER = "http://192.168.137.88:8000"
DJANGO_API = "/api/frames/ingest"
AUTH_TOKEN = "dev_token_001"
DEVICE_ID = "mlu220-01"
PUSH_INTERVAL_MS = 2000
TIMEOUT = 5
MAX_RETRIES = 3
RETRY_DELAY = 2
LOG_LEVEL = logging.INFO

class CNMonToDjangoBridge:
    
    def __init__(self, server_url, token, device_id, interval_ms=2000):
        self.server_url = server_url.rstrip('/') + DJANGO_API  #Django实际的url
        self.token = token
        self.device_id = device_id
        self.interval_ms = interval_ms
        self.interval = interval_ms / 1000.0  # 转换为秒
        self.seq = 0
        
        self.headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json"
        }
        
        self.success_count = 0
        self.fail_count = 0
        self.consecutive_failures = 0
        self.last_success_time = None
        
        # 设置日志
        self.setup_logging()
        
        print(f"[CNMon] 设备: {self.device_id}")
        print(f"[Django] 目标服务器: {self.server_url}")
        print(f"[Interval] 推送间隔: {self.interval_ms}ms (每{self.interval:.1f}秒)")
        print("=" * 60)
    
    def setup_logging(self):
        logging.basicConfig(
            level=LOG_LEVEL,
            format='%(asctime)s - %(levelname)s - %(message)s',
            handlers=[
                logging.FileHandler('cnmon_bridge.log'),
                logging.StreamHandler()
            ]
        )
        self.logger = logging.getLogger(__name__)
    
    def check_network_connectivity(self, host, port=8000, timeout=3):
        try:
            sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            sock.settimeout(timeout)
            result = sock.connect_ex((host, port))
            sock.close()
            return result == 0
        except Exception as e:
            self.logger.warning(f"网络连接检查失败: {e}")
            return False
    
    def test_django_connection(self):
        try:
            from urllib.parse import urlparse
            parsed_url = urlparse(self.server_url)
            host = parsed_url.hostname
            port = parsed_url.port or 8000
            
            if self.check_network_connectivity(host, port):
                self.logger.info(f"Django服务器连接正常: {host}:{port}")
                return True
            else:
                self.logger.error(f"无法连接到Django服务器: {host}:{port}")
                return False
        except Exception as e:
            self.logger.error(f"连接测试失败: {e}")
            return False
        
    def parse_cnmon_output(self, output):
        try:
            lines = output.strip().split('\n')
            
            data = {
                'type': 'resource_data',
                'timestamp': datetime.now().isoformat(),
                'device_id': self.device_id,
                'utilization': {
                    'mlu_cores': [0, 0, 0, 0], 
                    'cpu_cores': [0, 0, 0, 0]
                },
                'system_status': {
                    'board_temp': 0,
                    'fan_speed': 0
                },
                'power': {
                    'usage': 0.0
                },
                'memory': {
                    'cpu': {
                        'total_mb': None,
                        'used_mb': None,
                        'free_mb': None
                    },
                    'mlu': {
                        'total_mb': None,
                        'used_mb': None,
                        'channel_pool_mb': None
                    }
                }
            }
            
            for line in lines:
                line = line.strip()
                if not line or line.startswith('=') or line.startswith('CNMON'):
                    continue
                    
                try:
                    if 'MLU 0-3' in line:
                        values = re.findall(r'(\d+)\s*%', line)
                        if len(values) >= 4:
                            data['utilization']['mlu_cores'] = [int(v) for v in values[:4]]
                        elif len(values) > 0:
                            mlu_cores = [int(v) for v in values]
                            while len(mlu_cores) < 4:
                                mlu_cores.append(0)
                            data['utilization']['mlu_cores'] = mlu_cores
                        else:
                            values = re.findall(r'\b(\d+)\b', line)
                            if len(values) >= 4:
                                data['utilization']['mlu_cores'] = [int(v) for v in values[:4]]
                            elif len(values) > 0:
                                mlu_cores = [int(v) for v in values]
                                while len(mlu_cores) < 4:
                                    mlu_cores.append(0)
                                data['utilization']['mlu_cores'] = mlu_cores
                    
                    elif 'Device CPU Core 0-3' in line:
                        values = re.findall(r'(\d+)\s*%', line)
                        if len(values) >= 4:
                            data['utilization']['cpu_cores'] = [int(v) for v in values[:4]]
                        elif len(values) > 0:
                            cpu_cores = [int(v) for v in values]
                            while len(cpu_cores) < 4:
                                cpu_cores.append(0)
                            data['utilization']['cpu_cores'] = cpu_cores
                        else:
                            values = re.findall(r'\b(\d+)\b', line)
                            if len(values) >= 4:
                                data['utilization']['cpu_cores'] = [int(v) for v in values[:4]]
                            elif len(values) > 0:
                                cpu_cores = [int(v) for v in values]
                                while len(cpu_cores) < 4:
                                    cpu_cores.append(0)
                                data['utilization']['cpu_cores'] = cpu_cores
                    
                    elif 'Physical Memory Usage' in line:
                        cpu_mem = self.extract_memory_triplet(line)
                        if cpu_mem:
                            data['memory']['cpu'].update(cpu_mem)

                    elif 'MLU Memory Usage' in line:
                        mlu_mem = self.extract_memory_triplet(line)
                        if mlu_mem:
                            data['memory']['mlu'].update({
                                'total_mb': mlu_mem.get('total_mb'),
                                'used_mb': mlu_mem.get('used_mb')
                            })

                    elif 'Channel Memory Usage' in line or 'Channel Memory Pool' in line:
                        pool_value = self.extract_channel_memory(line)
                        if pool_value is not None:
                            data['memory']['mlu']['channel_pool_mb'] = pool_value
                    
                    elif 'Board' in line and ':' in line and 'C' in line:
                        temp = re.search(r'(\d+)\s*C', line)
                        if temp:
                            data['system_status']['board_temp'] = int(temp.group(1))
                    
                    elif 'Usage' in line and ':' in line and 'W' in line:
                        usage = re.search(r'(\d+\.?\d*)\s*W', line)
                        if usage:
                            data['power']['usage'] = float(usage.group(1))
                            
                except (ValueError, IndexError) as e:
                    self.logger.warning(f"解析行数据失败: {line} - {e}")
                    continue
            
            if not any(data['utilization']['mlu_cores']) and not any(data['utilization']['cpu_cores']):
                self.logger.warning("未检测到有效的利用率数据")
            
            if not any(data['utilization']['mlu_cores']) and not any(data['utilization']['cpu_cores']):
                try:
                    for ln in lines:
                        if (('MLU' in ln) or ('mlu' in ln)) and ('%' in ln):
                            vals = re.findall(r'(\d+)\s*%', ln)
                            if vals:
                                m = [int(v) for v in vals[:4]]
                                while len(m) < 4:
                                    m.append(0)
                                data['utilization']['mlu_cores'] = m
                                break
                    for ln in lines:
                        if (('CPU' in ln) or ('cpu' in ln)) and ('%' in ln) and ('Memory' not in ln):
                            vals = re.findall(r'(\d+)\s*%', ln)
                            if vals:
                                c = [int(v) for v in vals[:4]]
                                while len(c) < 4:
                                    c.append(0)
                                data['utilization']['cpu_cores'] = c
                                break
                    if not data['system_status'].get('fan_speed'):
                        for ln in lines:
                            if ('Fan' in ln and 'Speed' in ln):
                                m = re.search(r'Fan\s*Speed\s*[:：]?\s*(\d+)', ln, re.IGNORECASE)
                                if m:
                                    data['system_status']['fan_speed'] = int(m.group(1))
                                    break
                except Exception:
                    pass

            return data
            
        except Exception as e:
            self.logger.error(f"解析cnmon输出失败: {e}")
            return None
    
    def extract_memory_triplet(self, line):
        matches = re.findall(r'(Total|Used|Free|Pool)\s*[:：]?\s*([\d\.]+)\s*(GB|MB)', line, re.IGNORECASE)
        if not matches:
            return None
        
        info = {}
        for label, value, unit in matches:
            try:
                mb_value = self.convert_to_mb(float(value), unit)
            except Exception:
                continue
            key = label.lower()
            if key == 'total':
                info['total_mb'] = mb_value
            elif key == 'used':
                info['used_mb'] = mb_value
            elif key == 'free':
                info['free_mb'] = mb_value
            elif key == 'pool':
                info['channel_pool_mb'] = mb_value
        return info if info else None

    def extract_channel_memory(self, line):
        match = re.search(r'([\d\.]+)\s*(GB|MB)', line, re.IGNORECASE)
        if match:
            return self.convert_to_mb(float(match.group(1)), match.group(2))
        return None

    def convert_to_mb(self, value, unit):
        unit = (unit or 'MB').upper()
        if unit == 'GB':
            return value * 1024
        if unit == 'TB':
            return value * 1024 * 1024
        return value

    def collect_cpu_memory_usage(self):
        try:
            result = subprocess.run(['free', '-m'], capture_output=True, text=True, timeout=3)
            if result.returncode == 0:
                for line in result.stdout.splitlines():
                    if line.lower().startswith('mem:'):
                        parts = line.split()
                        if len(parts) >= 4:
                            total = float(parts[1])
                            used = float(parts[2])
                            free = float(parts[3])
                            return {
                                'total_mb': total,
                                'used_mb': used,
                                'free_mb': free
                            }
        except Exception as e:
            self.logger.debug(f"采集free -m数据失败: {e}")
        
        try:
            with open('/proc/meminfo', 'r') as f:
                meminfo = f.read()
            total = re.search(r'MemTotal:\s*(\d+)', meminfo)
            free = re.search(r'MemAvailable:\s*(\d+)', meminfo)
            if total:
                total_mb = int(total.group(1)) / 1024
                free_mb = int(free.group(1)) / 1024 if free else None
                used_mb = total_mb - free_mb if (free_mb is not None) else None
                return {
                    'total_mb': total_mb,
                    'used_mb': used_mb,
                    'free_mb': free_mb
                }
        except Exception as e:
            self.logger.debug(f"解析/proc/meminfo失败: {e}")
        return None
    
    def get_cnmon_data(self):
        try:
            result = subprocess.run(['cnmon', 'info'], 
                                  capture_output=True, 
                                  text=True, 
                                  timeout=5)
            
            if result.returncode == 0:
                if self.logger.isEnabledFor(logging.DEBUG):
                    self.logger.debug("cnmon info raw output:\n" + result.stdout)
                data = self.parse_cnmon_output(result.stdout)
                if data is not None:
                    cpu_mem = self.collect_cpu_memory_usage()
                    if cpu_mem:
                        data.setdefault('memory', {}).setdefault('cpu', {}).update(cpu_mem)
                    try:
                        data['threads'] = self.get_thread_info(top_n=16)
                    except Exception:
                        pass
                    try:
                        if not data.get('system_status', {}).get('fan_speed'):
                            m = re.search(r'Fan\s*Speed\s*[:：]?\s*(\d+)\s*%?', result.stdout, re.IGNORECASE)
                            if m:
                                data.setdefault('system_status', {})['fan_speed'] = int(m.group(1))
                    except Exception:
                        pass
                return data
            else:
                print(f"[ERROR] cnmon命令执行失败: {result.stderr}")
                return None
                
        except subprocess.TimeoutExpired:
            print("[ERROR] cnmon命令执行超时")
            return None
        except FileNotFoundError:
            print("[ERROR] cnmon命令未找到，请确保:")
            print("1. 在MLU220板子上运行此脚本")
            print("2. 已安装CNMon工具")
            print("3. cnmon命令在PATH中")
            return None
        except Exception as e:
            print(f"[ERROR] 执行cnmon命令时出错: {e}")
            return None
    
    def get_thread_info(self, top_n=16):
        threads = []
        try:
            cmd = ['ps', '-eLo', 'pid,tid,pcpu,pmem,psr,stat,comm', '--sort=-pcpu']
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=3)
            if res.returncode == 0 and res.stdout:
                lines = res.stdout.strip().split('\n')
                for line in lines[1:1+top_n]:  # 跳过表头
                    parts = line.split()
                    if len(parts) >= 7:
                        try:
                            pid = int(parts[0]); tid = int(parts[1])
                            cpu = float(parts[2]); mem = float(parts[3])
                            core = parts[4]; state = parts[5]
                            name = ' '.join(parts[6:])
                            threads.append({
                                'pid': pid, 'tid': tid, 'name': name,
                                'cpu': cpu, 'mem': mem, 'core': core, 'state': state
                            })
                        except Exception:
                            continue
        except Exception:
            return threads
        return threads

    def push_to_django(self, data, retry_count=0):
        try:
            mlu_cores = data.get('utilization', {}).get('mlu_cores', [0, 0, 0, 0])
            cpu_cores = data.get('utilization', {}).get('cpu_cores', [0, 0, 0, 0])
            api_data = data
            
            self.logger.debug(f"发送数据到Django: {json.dumps(api_data, indent=2)}")
            
            response = requests.post(
                self.server_url,
                json=api_data,
                headers=self.headers,
                timeout=TIMEOUT
            )
            
            if response.status_code == 200:
                self.success_count += 1
                self.consecutive_failures = 0
                self.last_success_time = time.time()
                
                board_temp = data.get('system_status', {}).get('board_temp', 0)
                fan_speed = data.get('system_status', {}).get('fan_speed', 0)
                power_usage = data.get('power', {}).get('usage', 0)
                
                status_msg = f"[{self.seq:4d}] OK MLU={mlu_cores} CPU={cpu_cores} Fan={fan_speed}% Temp={board_temp}°C Power={power_usage}W"
                print(status_msg)
                self.logger.info(status_msg)
                return True
            else:
                self.fail_count += 1
                self.consecutive_failures += 1
                error_msg = f"[{self.seq:4d}] FAIL HTTP {response.status_code}: {response.text}"
                print(error_msg)
                self.logger.error(error_msg)
                
                if self.consecutive_failures >= 5:
                    self.logger.warning("连续失败次数过多，尝试重新连接...")
                    if self.test_django_connection():
                        self.consecutive_failures = 0
                
                return False
                
        except requests.exceptions.Timeout:
            self.fail_count += 1
            self.consecutive_failures += 1
            error_msg = f"[{self.seq:4d}] FAIL 连接超时"
            print(error_msg)
            self.logger.error(error_msg)
            return False
            
        except requests.exceptions.ConnectionError:
            self.fail_count += 1
            self.consecutive_failures += 1
            error_msg = f"[{self.seq:4d}] FAIL 连接失败"
            print(error_msg)
            self.logger.error(error_msg)
            
            # 连接失败时，尝试重新连接
            if retry_count < MAX_RETRIES:
                self.logger.info(f"连接失败，{RETRY_DELAY}秒后重试 (第{retry_count + 1}次)")
                time.sleep(RETRY_DELAY)
                return self.push_to_django(data, retry_count + 1)
            
            return False
            
        except Exception as e:
            self.fail_count += 1
            self.consecutive_failures += 1
            error_msg = f"[{self.seq:4d}] FAIL 错误: {e}"
            print(error_msg)
            self.logger.error(error_msg)
            return False
        
        finally:
            self.seq += 1
    
    def run(self):
        print("[START] MLU220资源监控数据桥接器启动")
        print("按 Ctrl+C 停止")
        print("=" * 60)
        
        print("[INIT] 测试Django服务器连接...")
        if not self.test_django_connection():
            print("[WARN] Django服务器连接失败，但将继续尝试...")
        else:
            print("[INIT] Django服务器连接正常")
        
        print()
        
        last_push_time = 0
        last_status_time = 0
        
        try:
            while True:
                current_time = time.time()
                
                if current_time - last_push_time >= self.interval:
                    data = self.get_cnmon_data()
                    
                    if data:
                        success = self.push_to_django(data)
                        last_push_time = current_time
                    else:
                        print(f"[SKIP] 获取数据失败，跳过本次推送")
                        self.logger.warning("获取cnmon数据失败")
                        time.sleep(1)
                else:
                    time.sleep(0.1)
                
                if current_time - last_status_time >= 30:
                    success_rate = (self.success_count / (self.success_count + self.fail_count) * 100) if (self.success_count + self.fail_count) > 0 else 0
                    status_msg = f"[STAT] 成功: {self.success_count}, 失败: {self.fail_count}, 成功率: {success_rate:.1f}%"
                    print(status_msg)
                    self.logger.info(status_msg)
                    last_status_time = current_time
                    
        except KeyboardInterrupt:
            print()
            print("=" * 60)
            print("[STOP] 用户终止")
            success_rate = (self.success_count / (self.success_count + self.fail_count) * 100) if (self.success_count + self.fail_count) > 0 else 0
            print(f"[STAT] 成功: {self.success_count}, 失败: {self.fail_count}, 成功率: {success_rate:.1f}%")
            if self.last_success_time:
                print(f"[STAT] 最后成功时间: {datetime.fromtimestamp(self.last_success_time).strftime('%Y-%m-%d %H:%M:%S')}")
            print("=" * 60)
            sys.exit(0)
        except Exception as e:
            error_msg = f"[FATAL] 致命错误: {e}"
            print(error_msg)
            self.logger.critical(error_msg)
            sys.exit(1)


def main():
    bridge = CNMonToDjangoBridge(
        server_url=DJANGO_SERVER,
        token=AUTH_TOKEN,
        device_id=DEVICE_ID,
        interval_ms=PUSH_INTERVAL_MS
    )
    bridge.run()


if __name__ == "__main__":
    main()




