#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
UDP数据桥接脚本
功能：接收电台UDP数据 → 解析 → 通过HTTP POST发送到Django后端

数据流：
电台 → UDP(8898) → 本脚本 → HTTP POST → Django → WebSocket → 前端

运行方法：
python udp_to_django_bridge.py --server http://192.168.1.100:8000
"""

import socket
import struct
import json
import requests
import time
import argparse
import sys
from datetime import datetime
from collections import deque
import numpy as np

# ==================== 配置参数 ====================

# UDP接收配置
UDP_IP = "0.0.0.0"  # 监听所有网卡
UDP_PORT = 8898  # 监听端口（与电台发送端口一致）

# Django服务器配置（默认值，可通过命令行参数修改）
DJANGO_SERVER = "http://192.168.137.66:8000"
DJANGO_API = "/api/frames/ingest"
AUTH_TOKEN = "dev_token_001"
DEVICE_ID = "mlu220-01"

# 推送频率控制
PUSH_RATE = 10  # Hz
TIMEOUT = 5  # 连接超时


# ==================================================


class UDPtoDjangoBridge:
    """UDP到Django的数据桥接器"""

    def __init__(self, server_url, token, device_id, rate=10):
        self.server_url = server_url.rstrip('/') + DJANGO_API
        self.token = token
        self.device_id = device_id
        self.rate = rate
        self.interval = 1.0 / rate
        self.seq = 0

        self.headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json"
        }

        self.success_count = 0
        self.fail_count = 0

        # 用于压缩率计算
        self.compression_history = deque(maxlen=100)

        # 创建UDP socket
        self.udp_sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.udp_sock.bind((UDP_IP, UDP_PORT))

        print(f"[UDP] 监听 {UDP_IP}:{UDP_PORT}")
        print(f"[Django] 目标服务器: {self.server_url}")
        print(f"[Device] 设备ID: {self.device_id}")
        print(f"[Rate] 推送频率: {self.rate} Hz")
        print("=" * 60)

    def parse_udp_packet(self, data):
        """
        解析UDP数据包
        返回: dict包含解析后的payload
        """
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
            print(f"[ERROR] 解析失败: {e}")
            return {"success": False, "error": str(e)}

    def extract_sps_data(self, payload):
        """
        从payload中提取SPS数据
        返回: channels (list of 8 floats)
        """
        try:
            # 根据UDP_radio_test_v9_looptest.py的逻辑
            # SPS数据在 payload['EMD']['sps']
            sps = payload.get('EMD', {}).get('sps', [])

            if not isinstance(sps, list) or len(sps) != 8:
                # 如果格式不对，尝试其他可能的位置
                sps = payload.get('sps', [])

            # 确保有8个值
            if len(sps) != 8:
                print(f"[WARN] SPS数据长度不是8: {len(sps)}")
                # 填充或截断
                sps = (sps + [0] * 8)[:8]

            # 转换为浮点数
            channels = [float(v) for v in sps]

            return channels

        except Exception as e:
            print(f"[ERROR] 提取SPS数据失败: {e}")
            # 返回默认值
            return [0.0] * 8

    def detect_jamming(self, channels):
        """
        简单的干扰检测
        返回: jam_type, dirty_channels, clean_candidates
        """
        threshold = 6.0  # 干扰阈值

        dirty = [i for i, val in enumerate(channels) if val > threshold]
        clean = [i for i in range(8) if i not in dirty]

        if len(dirty) == 0:
            jam_type = "none"
        elif len(dirty) <= 2:
            jam_type = "fixed"
        else:
            jam_type = "sweep"

        return jam_type, dirty, clean

    def calculate_compression_rate(self, original_data, payload_size):
        """
        计算压缩率（模拟）
        这里简化处理，实际应该是交互语言模块的压缩结果
        """
        try:
            # 原始数据大小
            original_size = sys.getsizeof(str(original_data))

            # 假设压缩后的大小（实际应该是语义压缩后的大小）
            compressed_size = payload_size

            # 压缩率
            rate = compressed_size / original_size if original_size > 0 else 1.0

            self.compression_history.append(rate)

            return rate

        except Exception as e:
            print(f"[ERROR] 计算压缩率失败: {e}")
            return 1.0

    def push_to_django(self, channels, jam_type, dirty, clean, compression_rate):
        """推送数据到Django"""
        try:
            # 构造数据包
            data = {
                "ts": datetime.utcnow().strftime("%Y-%m-%dT%H:%M:%S.%fZ")[:-3] + "Z",
                "src": self.device_id,
                "seq": self.seq,
                "channels": channels,
                "jam_type": jam_type,
                "dirty_channels": dirty,
                "clean_candidates": clean,
                "compression_rate": compression_rate  # 新增字段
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
                self.success_count += 1
                result = response.json()
                print(f"[{self.seq:4d}] OK jam={jam_type:6s} comp={compression_rate:.2%} dirty={dirty}")
                return True
            else:
                self.fail_count += 1
                print(f"[{self.seq:4d}] FAIL HTTP {response.status_code}: {response.text}")
                return False

        except requests.exceptions.Timeout:
            self.fail_count += 1
            print(f"[{self.seq:4d}] FAIL 连接超时")
            return False

        except requests.exceptions.ConnectionError:
            self.fail_count += 1
            print(f"[{self.seq:4d}] FAIL 连接失败")
            return False

        except Exception as e:
            self.fail_count += 1
            print(f"[{self.seq:4d}] FAIL 错误: {e}")
            return False

        finally:
            self.seq += 1

    def run(self):
        """主循环"""
        print("[START] UDP数据桥接器启动")
        print("按 Ctrl+C 停止")
        print("=" * 60)
        print()

        last_push_time = 0

        try:
            while True:
                # 1. 接收UDP数据
                try:
                    data, addr = self.udp_sock.recvfrom(10000)
                    print(f"\n[UDP] 收到来自 {addr} 的数据，长度: {len(data)} 字节")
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

                # 4. 干扰检测
                jam_type, dirty, clean = self.detect_jamming(channels)

                # 5. 计算压缩率
                compression_rate = self.calculate_compression_rate(payload, raw_size)

                # 6. 频率控制：按照设定频率推送
                current_time = time.time()
                if current_time - last_push_time >= self.interval:
                    # 7. 推送到Django
                    success = self.push_to_django(
                        channels, jam_type, dirty, clean, compression_rate
                    )
                    last_push_time = current_time
                else:
                    print(f"[SKIP] 频率控制，跳过本次推送")

        except KeyboardInterrupt:
            print()
            print("=" * 60)
            print("[STOP] 用户终止")
            print(f"[STAT] 成功: {self.success_count}, 失败: {self.fail_count}")
            print("=" * 60)
            sys.exit(0)
        except Exception as e:
            print(f"[FATAL] 致命错误: {e}")
            sys.exit(1)
        finally:
            self.udp_sock.close()


def main():
    """主函数"""
    global UDP_PORT
    parser = argparse.ArgumentParser(description='UDP到Django数据桥接器')
    parser.add_argument('--server', default=DJANGO_SERVER,
                        help=f'Django服务器地址 (默认: {DJANGO_SERVER})')
    parser.add_argument('--token', default=AUTH_TOKEN,
                        help=f'认证Token (默认: {AUTH_TOKEN})')
    parser.add_argument('--device', default=DEVICE_ID,
                        help=f'设备ID (默认: {DEVICE_ID})')
    parser.add_argument('--rate', type=int, default=PUSH_RATE,
                        help=f'推送频率(Hz) (默认: {PUSH_RATE})')
    parser.add_argument('--udp-port', type=int, default=UDP_PORT,
                        help=f'UDP监听端口 (默认: {UDP_PORT})')

    args = parser.parse_args()

    UDP_PORT = args.udp_port

    # 创建桥接器
    bridge = UDPtoDjangoBridge(
        server_url=args.server,
        token=args.token,
        device_id=args.device,
        rate=args.rate
    )

    # 运行
    bridge.run()


if __name__ == "__main__":
    main()

