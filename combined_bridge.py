#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
综合数据桥接脚本
功能：同时处理SPS信息和220资源利用情况，发送到前端

数据流：
1. MLU220 → cnmon info → 资源监控数据 → HTTP POST → Django → WebSocket → 前端
2. 电台 → UDP(8898) → SPS数据 → HTTP POST → Django → WebSocket → 前端
"""

import subprocess
import json
import requests
import time
import argparse
import sys
import re
import socket
import struct
import logging
import threading
from datetime import datetime
from collections import deque
import numpy as np

# ==================== 配置参数 ====================

# Django服务器配置（默认值，可通过命令行参数修改）
DJANGO_SERVER = "http://192.168.137.66:8000"  # 上位机IP
DJANGO_API = "/api/frames/ingest"
AUTH_TOKEN = "dev_token_001"
DEVICE_ID = "mlu220-01"
MLU220_IP = "192.168.137.50"  # 220板子IP

# UDP接收配置
UDP_IP = "0.0.0.0"  # 监听所有网卡
UDP_PORT = 8898  # 监听端口（与电台发送端口一致）

# 推送频率控制
RESOURCE_PUSH_INTERVAL_MS = 2000  # 资源监控推送间隔（毫秒），默认2秒
SPS_PUSH_RATE = 10  # SPS数据推送频率（Hz）
TIMEOUT = 5  # 连接超时
MAX_RETRIES = 3  # 最大重试次数
RETRY_DELAY = 2  # 重试延迟（秒）

# 日志配置
LOG_LEVEL = logging.INFO


# ==================================================

class CombinedBridge:
    """综合数据桥接器 - 同时处理SPS和资源监控数据"""

    def __init__(self, server_url, token, device_id, resource_interval_ms=2000, sps_rate=10):
        self.server_url = server_url.rstrip('/') + DJANGO_API
        self.token = token
        self.device_id = device_id
        self.resource_interval_ms = resource_interval_ms
        self.resource_interval = resource_interval_ms / 1000.0  # 转换为秒
        self.sps_rate = sps_rate
        self.sps_interval = 1.0 / sps_rate

        self.headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json"
        }

        # 统计信息
        self.resource_success_count = 0
        self.resource_fail_count = 0
        self.sps_success_count = 0
        self.sps_fail_count = 0

        # 序列号
        self.resource_seq = 0
        self.sps_seq = 0

        # 设置日志
        self.setup_logging()

        # 创建UDP socket用于SPS数据
        self.udp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.udp_sock.bind((UDP_IP, UDP_PORT))
        self.udp_sock.settimeout(1.0)  # 设置超时，避免阻塞

        # 用于压缩率计算
        self.compression_history = deque(maxlen=100)

        print(f"[Combined] 设备: {self.device_id}")
        print(f"[Django] 目标服务器: {self.server_url}")
        print(f"[Resource] 资源监控推送间隔: {self.resource_interval_ms}ms")
        print(f"[SPS] UDP监听: {UDP_IP}:{UDP_PORT}, 推送频率: {self.sps_rate}Hz")
        print("=" * 60)

    def setup_logging(self):
        """设置日志记录"""
        logging.basicConfig(
            level=LOG_LEVEL,
            format='%(asctime)s - %(levelname)s - %(message)s',
            handlers=[
                logging.FileHandler('combined_bridge.log'),
                logging.StreamHandler()
            ]
        )
        self.logger = logging.getLogger(__name__)

    def check_network_connectivity(self, host, port=8000, timeout=3):
        """检查网络连接状态"""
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
        """测试Django服务器连接"""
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

    # ==================== 资源监控相关方法 ====================

    def parse_cnmon_output(self, output):
        """解析cnmon info命令输出"""
        try:
            lines = output.strip().split('\n')

            # 初始化数据结构
            data = {
                'type': 'resource_data',
                'ts': datetime.now().isoformat(),
                'src': self.device_id,
                'device_id': self.device_id,
                'seq': self.resource_seq,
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
                }
            }

            for line in lines:
                line = line.strip()
                if not line or line.startswith('=') or line.startswith('CNMON'):
                    continue

                try:
                    # 1. 解析MLU核心利用率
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

                    # 2. 解析CPU核心利用率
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

                    # 3. 解析温度
                    elif 'Board' in line and ':' in line and 'C' in line:
                        temp = re.search(r'(\d+)\s*C', line)
                        if temp:
                            data['system_status']['board_temp'] = int(temp.group(1))

                    # 4. 解析功耗
                    elif 'Usage' in line and ':' in line and 'W' in line:
                        usage = re.search(r'(\d+\.?\d*)\s*W', line)
                        if usage:
                            data['power']['usage'] = float(usage.group(1))

                except (ValueError, IndexError) as e:
                    self.logger.warning(f"解析行数据失败: {line} - {e}")
                    continue

            # 验证数据完整性
            if not any(data['utilization']['mlu_cores']) and not any(data['utilization']['cpu_cores']):
                self.logger.warning("未检测到有效的利用率数据")

            return data

        except Exception as e:
            self.logger.error(f"解析cnmon输出失败: {e}")
            return None

    def get_cnmon_data(self):
        """执行cnmon info命令并解析结果"""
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
                    # 添加线程信息
                    try:
                        data['threads'] = self.get_thread_info(top_n=16)
                    except Exception:
                        pass
                    # 若风扇转速仍为0，尝试在原始输出中额外解析一次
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
        """在 Ubuntu 18.04 上抓取前 N 个线程占用（按 CPU 降序）"""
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

    def push_resource_data(self, data, retry_count=0):
        """推送资源监控数据到Django"""
        try:
            # 调试：打印发送的数据
            self.logger.debug(f"发送资源数据到Django: {json.dumps(data, indent=2)}")

            # 发送HTTP POST请求
            response = requests.post(
                self.server_url,
                json=data,
                headers=self.headers,
                timeout=TIMEOUT
            )

            # 检查响应
            if response.status_code == 200:
                self.resource_success_count += 1

                # 显示推送状态
                mlu_cores = data.get('utilization', {}).get('mlu_cores', [0, 0, 0, 0])
                cpu_cores = data.get('utilization', {}).get('cpu_cores', [0, 0, 0, 0])
                board_temp = data.get('system_status', {}).get('board_temp', 0)
                fan_speed = data.get('system_status', {}).get('fan_speed', 0)
                power_usage = data.get('power', {}).get('usage', 0)

                status_msg = f"[R{self.resource_seq:4d}] OK MLU={mlu_cores} CPU={cpu_cores} Fan={fan_speed}% Temp={board_temp}°C Power={power_usage}W"
                print(status_msg)
                self.logger.info(status_msg)
                return True
            else:
                self.resource_fail_count += 1
                error_msg = f"[R{self.resource_seq:4d}] FAIL HTTP {response.status_code}: {response.text}"
                print(error_msg)
                self.logger.error(error_msg)
                return False

        except requests.exceptions.Timeout:
            self.resource_fail_count += 1
            error_msg = f"[R{self.resource_seq:4d}] FAIL 连接超时"
            print(error_msg)
            self.logger.error(error_msg)
            return False

        except requests.exceptions.ConnectionError:
            self.resource_fail_count += 1
            error_msg = f"[R{self.resource_seq:4d}] FAIL 连接失败"
            print(error_msg)
            self.logger.error(error_msg)

            # 连接失败时，尝试重新连接
            if retry_count < MAX_RETRIES:
                self.logger.info(f"连接失败，{RETRY_DELAY}秒后重试 (第{retry_count + 1}次)")
                time.sleep(RETRY_DELAY)
                return self.push_resource_data(data, retry_count + 1)

            return False

        except Exception as e:
            self.resource_fail_count += 1
            error_msg = f"[R{self.resource_seq:4d}] FAIL 错误: {e}"
            print(error_msg)
            self.logger.error(error_msg)
            return False

        finally:
            self.resource_seq += 1

    # ==================== SPS数据相关方法 ====================

    def parse_udp_packet(self, data):
        """解析UDP数据包"""
        try:
            if len(data) < 7:
                raise ValueError("数据包长度不足")

            # 解析帧头 0x55AA
            header = struct.unpack('>H', data[0:2])[0]
            if header != 0x55AA:
                raise ValueError(f"帧头错误: {hex(header)}")

            # 解析其他字段
            byte_3 = data[2]
            byte_4 = data[3]
            data_len = struct.unpack('>H', data[4:6])[0]
            payload = data[6:6 + data_len]

            # 解析JSON
            json_str = payload.decode('utf-8')
            json_data = json.loads(json_str)

            return {
                "success": True,
                "payload": json_data,
                "raw_size": len(data)
            }

        except Exception as e:
            self.logger.warning(f"解析UDP包失败: {e}")
            return {"success": False, "error": str(e)}

    def extract_sps_data(self, payload):
        """从payload中提取SPS数据"""
        try:
            # SPS数据在 payload['EMD']['sps']
            sps = payload.get('EMD', {}).get('sps', [])

            if not isinstance(sps, list) or len(sps) != 8:
                # 如果格式不对，尝试其他可能的位置
                sps = payload.get('sps', [])

            # 确保有8个值
            if len(sps) != 8:
                self.logger.warning(f"SPS数据长度不是8: {len(sps)}")
                # 填充或截断
                sps = (sps + [0] * 8)[:8]

            # 转换为浮点数
            channels = [float(v) for v in sps]

            return channels

        except Exception as e:
            self.logger.error(f"提取SPS数据失败: {e}")
            # 返回默认值
            return [0.0] * 8

    def calculate_compression_rate(self, original_data, payload_size):
        """计算压缩率（模拟）"""
        try:
            # 原始数据大小
            original_size = sys.getsizeof(str(original_data))

            # 假设压缩后的大小
            compressed_size = payload_size

            # 压缩率
            rate = compressed_size / original_size if original_size > 0 else 1.0

            self.compression_history.append(rate)

            return rate

        except Exception as e:
            self.logger.error(f"计算压缩率失败: {e}")
            return 1.0

    def push_sps_data(self, channels, compression_rate):
        """推送SPS数据到Django"""
        try:
            # 构造数据包
            data = {
                "ts": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%S.%fZ")[:-3] + "Z",
                "src": self.device_id,
                "seq": self.sps_seq,
                "channels": channels,
                "compression_rate": compression_rate
            }

            # 发送HTTP POST请求
            response = requests.post(
                self.server_url,
                json=data,
                headers=self.headers,
                timeout=TIMEOUT
            )

            # 检查响应
            if response.status_code == 200:
                self.sps_success_count += 1
                print(f"[S{self.sps_seq:4d}] OK SPS={channels[:4]} comp={compression_rate:.2%}")
                return True
            else:
                self.sps_fail_count += 1
                print(f"[S{self.sps_seq:4d}] FAIL HTTP {response.status_code}: {response.text}")
                return False

        except requests.exceptions.Timeout:
            self.sps_fail_count += 1
            print(f"[S{self.sps_seq:4d}] FAIL 连接超时")
            return False

        except requests.exceptions.ConnectionError:
            self.sps_fail_count += 1
            print(f"[S{self.sps_seq:4d}] FAIL 连接失败")
            return False

        except Exception as e:
            self.sps_fail_count += 1
            print(f"[S{self.sps_seq:4d}] FAIL 错误: {e}")
            return False

        finally:
            self.sps_seq += 1

    # ==================== 主循环方法 ====================

    def resource_monitor_loop(self):
        """资源监控循环"""
        last_push_time = 0

        while True:
            current_time = time.time()

            # 频率控制：按照设定频率推送
            if current_time - last_push_time >= self.resource_interval:
                # 1. 获取cnmon数据
                data = self.get_cnmon_data()

                if data:
                    # 2. 推送到Django
                    success = self.push_resource_data(data)
                    last_push_time = current_time
                else:
                    self.logger.warning("获取cnmon数据失败")
                    time.sleep(1)  # 失败时等待1秒再重试
            else:
                # 等待下次推送时间
                time.sleep(0.1)

    def sps_monitor_loop(self):
        """SPS数据监控循环"""
        last_push_time = 0

        while True:
            try:
                # 1. 接收UDP数据
                try:
                    data, addr = self.udp_sock.recvfrom(10000)
                    self.logger.debug(f"收到来自 {addr} 的UDP数据，长度: {len(data)} 字节")
                except socket.timeout:
                    continue

                # 2. 解析UDP包
                parsed = self.parse_udp_packet(data)
                if not parsed["success"]:
                    continue

                payload = parsed["payload"]
                raw_size = parsed["raw_size"]

                # 3. 提取SPS数据
                channels = self.extract_sps_data(payload)

                # 4. 计算压缩率
                compression_rate = self.calculate_compression_rate(payload, raw_size)

                # 5. 频率控制：按照设定频率推送
                current_time = time.time()
                if current_time - last_push_time >= self.sps_interval:
                    # 6. 推送到Django
                    success = self.push_sps_data(channels, compression_rate)
                    last_push_time = current_time
                else:
                    self.logger.debug("SPS频率控制，跳过本次推送")

            except Exception as e:
                self.logger.error(f"SPS监控循环错误: {e}")
                time.sleep(1)

    def run(self):
        """主循环"""
        print("[START] 综合数据桥接器启动")
        print("按 Ctrl+C 停止")
        print("=" * 60)

        # 启动时测试连接
        print("[INIT] 测试Django服务器连接...")
        if not self.test_django_connection():
            print("[WARN] Django服务器连接失败，但将继续尝试...")
        else:
            print("[INIT] Django服务器连接正常")

        print()

        last_status_time = 0

        try:
            # 创建两个线程分别处理资源监控和SPS数据
            resource_thread = threading.Thread(target=self.resource_monitor_loop, daemon=True)
            sps_thread = threading.Thread(target=self.sps_monitor_loop, daemon=True)

            # 启动线程
            resource_thread.start()
            sps_thread.start()

            print("[INFO] 资源监控线程已启动")
            print("[INFO] SPS数据监控线程已启动")
            print()

            # 主线程负责状态统计
            while True:
                current_time = time.time()

                # 每30秒显示一次状态统计
                if current_time - last_status_time >= 30:
                    resource_total = self.resource_success_count + self.resource_fail_count
                    sps_total = self.sps_success_count + self.sps_fail_count

                    resource_rate = (self.resource_success_count / resource_total * 100) if resource_total > 0 else 0
                    sps_rate = (self.sps_success_count / sps_total * 100) if sps_total > 0 else 0

                    status_msg = f"[STAT] 资源监控: 成功={self.resource_success_count}, 失败={self.resource_fail_count}, 成功率={resource_rate:.1f}%"
                    print(status_msg)
                    status_msg = f"[STAT] SPS数据: 成功={self.sps_success_count}, 失败={self.sps_fail_count}, 成功率={sps_rate:.1f}%"
                    print(status_msg)
                    self.logger.info(f"状态统计 - 资源监控成功率: {resource_rate:.1f}%, SPS数据成功率: {sps_rate:.1f}%")
                    last_status_time = current_time

                time.sleep(1)

        except KeyboardInterrupt:
            print()
            print("=" * 60)
            print("[STOP] 用户终止")

            resource_total = self.resource_success_count + self.resource_fail_count
            sps_total = self.sps_success_count + self.sps_fail_count

            resource_rate = (self.resource_success_count / resource_total * 100) if resource_total > 0 else 0
            sps_rate = (self.sps_success_count / sps_total * 100) if sps_total > 0 else 0

            print(
                f"[STAT] 资源监控: 成功={self.resource_success_count}, 失败={self.resource_fail_count}, 成功率={resource_rate:.1f}%")
            print(f"[STAT] SPS数据: 成功={self.sps_success_count}, 失败={self.sps_fail_count}, 成功率={sps_rate:.1f}%")
            print("=" * 60)
            sys.exit(0)
        except Exception as e:
            error_msg = f"[FATAL] 致命错误: {e}"
            print(error_msg)
            self.logger.critical(error_msg)
            sys.exit(1)
        finally:
            self.udp_sock.close()


def main():
    """主函数"""
    global TIMEOUT, MAX_RETRIES, RETRY_DELAY, LOG_LEVEL, UDP_PORT
    parser = argparse.ArgumentParser(
        description='综合数据桥接器 - 同时处理SPS和资源监控数据',
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
使用示例:
  python combined_bridge.py
  python combined_bridge.py --server http://192.168.137.66:8000
  python combined_bridge.py --resource-interval 1000 --sps-rate 5
  python combined_bridge.py --server http://192.168.137.66:8000 --token my_token
        """
    )

    parser.add_argument('--server', default=DJANGO_SERVER,
                        help=f'Django服务器地址 (默认: {DJANGO_SERVER})')
    parser.add_argument('--token', default=AUTH_TOKEN,
                        help=f'认证Token (默认: {AUTH_TOKEN})')
    parser.add_argument('--device', default=DEVICE_ID,
                        help=f'设备ID (默认: {DEVICE_ID})')
    parser.add_argument('--resource-interval', type=int, default=RESOURCE_PUSH_INTERVAL_MS,
                        help=f'资源监控推送间隔(毫秒) (默认: {RESOURCE_PUSH_INTERVAL_MS})')
    parser.add_argument('--sps-rate', type=int, default=SPS_PUSH_RATE,
                        help=f'SPS数据推送频率(Hz) (默认: {SPS_PUSH_RATE})')
    parser.add_argument('--udp-port', type=int, default=UDP_PORT,
                        help=f'UDP监听端口 (默认: {UDP_PORT})')
    parser.add_argument('--timeout', type=int, default=5,
                        help='连接超时时间(秒) (默认: 5)')
    parser.add_argument('--max-retries', type=int, default=3,
                        help='最大重试次数 (默认: 3)')
    parser.add_argument('--retry-delay', type=int, default=2,
                        help='重试延迟时间(秒) (默认: 2)')
    parser.add_argument('--verbose', '-v', action='store_true',
                        help='启用详细日志输出')

    args = parser.parse_args()

    # 设置全局参数
    TIMEOUT = args.timeout
    MAX_RETRIES = args.max_retries
    RETRY_DELAY = args.retry_delay
    UDP_PORT = args.udp_port

    # 设置日志级别
    if args.verbose:
        LOG_LEVEL = logging.DEBUG

    print("=" * 60)
    print("综合数据桥接器")
    print("=" * 60)
    print(f"目标服务器: {args.server}")
    print(f"设备ID: {args.device}")
    print(f"资源监控推送间隔: {args.resource_interval}ms")
    print(f"SPS数据推送频率: {args.sps_rate}Hz")
    print(f"UDP监听端口: {args.udp_port}")
    print(f"连接超时: {args.timeout}秒")
    print(f"最大重试: {args.max_retries}次")
    print(f"重试延迟: {args.retry_delay}秒")
    print("=" * 60)

    # 创建桥接器
    bridge = CombinedBridge(
        server_url=args.server,
        token=args.token,
        device_id=args.device,
        resource_interval_ms=args.resource_interval,
        sps_rate=args.sps_rate
    )

    # 运行
    bridge.run()


if __name__ == "__main__":
    main()
