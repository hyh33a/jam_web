#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
数据回放脚本 - 从JSON文件读取数据并回放
"""

# ========== 归一化超参数配置区域（手动调节） ==========
# 是否启用归一化
NORMALIZE_ENABLED = False

# 归一化方法: 'log'(对数), 'minmax'(最小最大), 'none'(不归一化)
NORMALIZE_METHOD = 'log'

# 归一化范围
MIN_RANGE = 0
MAX_RANGE = 1000

# 对数归一化缩放因子
# 数值越大，归一化后的值分布越均匀
LOG_SCALE = 15.0

# ========== 数据回放参数配置 ==========
# 默认数据文件
DEFAULT_DATA_FILE = 'database_实测/json_10_14/saopin_channel1-7_node1_and_node6.ndjson'

# 默认回放间隔（秒）
DEFAULT_INTERVAL = 0.5

# 默认最大帧数（None表示全部）
DEFAULT_MAX_FRAMES = None

# ========== 系统参数 ==========
# API配置
DEFAULT_URL = 'http://localhost:8000/api/frames/ingest'
DEFAULT_TOKEN = 'dev_token_001'
DEFAULT_DEVICE = 'mlu220-01'

import requests
import time
import json
import argparse
import os
import random
from pathlib import Path


def load_json_data(file_path):
    """加载JSON数据文件"""
    data = []
    with open(file_path, 'r', encoding='utf-8') as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    data.append(json.loads(line))
                except json.JSONDecodeError:
                    continue
    return data


def normalize_sps_data(sps_data, method='log', min_range=0, max_range=1000, log_scale=15):
    """归一化SPS数据
    
    Args:
        sps_data: 原始SPS数据
        method: 归一化方法 ('log', 'minmax', 'none')
        min_range: 归一化后的最小值
        max_range: 归一化后的最大值
        log_scale: 对数归一化的缩放因子
    """
    if not sps_data:
        return sps_data
    
    if method == 'log':
        # 对数归一化：log(x + 1)，然后缩放到指定范围
        import math
        normalized = []
        for val in sps_data:
            if val > 0:
                log_val = math.log(val + 1)
                # 缩放到指定范围
                norm_val = min(max_range, max(min_range, log_val * (max_range - min_range) / log_scale))
                normalized.append(int(norm_val))
            else:
                normalized.append(min_range)
        return normalized
    elif method == 'minmax':
        # 最小-最大归一化：缩放到指定范围
        min_val = min(sps_data)
        max_val = max(sps_data)
        if max_val == min_val:
            return [int((min_range + max_range) / 2)] * len(sps_data)  # 如果所有值相同，设为中间值
        
        normalized = []
        for val in sps_data:
            norm_val = (val - min_val) / (max_val - min_val) * (max_range - min_range) + min_range
            normalized.append(int(norm_val))
        return normalized
    else:
        return sps_data


def push_frame_from_json(url, token, device_id, json_data, seq, normalize=True, normalize_method='log', 
                         min_range=0, max_range=1000, log_scale=15):
    """从JSON数据推送一帧数据"""
    headers = {
        "Authorization": f"Bearer {token}",
        "Content-Type": "application/json"
    }
    
    # 提取SPS数据
    sps_data = json_data.get('payload', {}).get('EMD', {}).get('sps', [])
    if len(sps_data) != 8:
        # 如果数据不足8个，用0填充
        sps_data = sps_data[:8] + [0] * (8 - len(sps_data))
    
    # 归一化SPS数据
    if normalize:
        sps_data = normalize_sps_data(sps_data, method=normalize_method, 
                                     min_range=min_range, max_range=max_range, log_scale=log_scale)
    
    # 提取网络拓扑数据
        # 获取网络拓扑数据，并为每个节点补充经纬度与CQI（如缺失）
    topo_data = json_data.get('payload', {}).get('ND', {}).get('topo', [])

    # 地图经纬度范围（可按需调整）
    LAT_MIN, LAT_MAX = 29.0, 42.0
    LON_MIN, LON_MAX = 98.0, 123.0
    # 为了让回放时同一节点位置连贯，使用缓存
    if not hasattr(push_frame_from_json, "_geo_cache"):
        push_frame_from_json._geo_cache = {}
    geo_cache = push_frame_from_json._geo_cache

    def ensure_geo(node_id):
        if node_id not in geo_cache:
            lat = random.uniform(LAT_MIN, LAT_MAX)
            lon = random.uniform(LON_MIN, LON_MAX)
            geo_cache[node_id] = {"lat": lat, "lon": lon}
        else:
            # 轻微随机游走，模拟位置变化
            jitter_lat = random.uniform(-0.02, 0.02)
            jitter_lon = random.uniform(-0.02, 0.02)
            geo_cache[node_id]["lat"] = min(LAT_MAX, max(LAT_MIN, geo_cache[node_id]["lat"] + jitter_lat))
            geo_cache[node_id]["lon"] = min(LON_MAX, max(LON_MIN, geo_cache[node_id]["lon"] + jitter_lon))
        return geo_cache[node_id]

    enriched_topo = []
    for entry in topo_data:
        pid = entry.get('pid')
        if not pid:
            continue
        pgeo = ensure_geo(pid)
        new_entry = {
            'pid': pid,
            'lat': pgeo['lat'],
            'lon': pgeo['lon'],
            'nbs': []
        }
        nbs = entry.get('nbs', []) or []
        for nb in nbs:
            rid = nb.get('rid')
            if not rid:
                continue
            rgeo = ensure_geo(rid)
            cqi = nb.get('cqi')
            if cqi is None:
                cqi = random.randint(50, 95)
            new_entry['nbs'].append({
                'rid': rid,
                'lat': rgeo['lat'],
                'lon': rgeo['lon'],
                'cqi': int(cqi)
            })
        enriched_topo.append(new_entry)
    
    # 构建数据包
    data = {
        "ts": json_data.get('timestamp', time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())),
        "src": device_id,
        "seq": seq,
        "channels": sps_data,
        "topology": enriched_topo,
        "packet_idx": json_data.get('packet_idx', seq)
    }
    
    try:
        response = requests.post(url, json=data, headers=headers, timeout=5)
        return response.status_code == 200, response.json()
    except Exception as e:
        return False, str(e)


def main():
    parser = argparse.ArgumentParser(description='数据回放脚本')
    
    # ========== 归一化超参数（手动调节区域） ==========
    parser.add_argument('--normalize', action='store_true', default=NORMALIZE_ENABLED,
                       help='是否归一化SPS数据')
    parser.add_argument('--no-normalize', action='store_false', dest='normalize',
                       help='不进行归一化处理')
    parser.add_argument('--normalize-method', choices=['log', 'minmax', 'none'], default=NORMALIZE_METHOD,
                       help='归一化方法：log(对数)、minmax(最小最大)或none(不归一化)')
    parser.add_argument('--min-range', type=int, default=MIN_RANGE,
                       help=f'归一化后的最小值 (默认: {MIN_RANGE})')
    parser.add_argument('--max-range', type=int, default=MAX_RANGE,
                       help=f'归一化后的最大值 (默认: {MAX_RANGE})')
    parser.add_argument('--log-scale', type=float, default=LOG_SCALE,
                       help=f'对数归一化的缩放因子 (默认: {LOG_SCALE})')
    
    # ========== 数据回放参数 ==========
    parser.add_argument('--data-file', 
                       default=DEFAULT_DATA_FILE,
                       help='JSON数据文件路径')
    parser.add_argument('--interval', type=float, default=DEFAULT_INTERVAL,
                       help='回放间隔(秒)')
    parser.add_argument('--max-frames', type=int, default=DEFAULT_MAX_FRAMES,
                       help='最大回放帧数（None表示全部）')
    
    # ========== 系统参数 ==========
    parser.add_argument('--url', default=DEFAULT_URL,
                       help='API地址')
    parser.add_argument('--token', default=DEFAULT_TOKEN,
                       help='认证Token')
    parser.add_argument('--device', default=DEFAULT_DEVICE,
                       help='设备ID')
    
    args = parser.parse_args()
    
    # 检查文件是否存在
    if not os.path.exists(args.data_file):
        print(f'错误：数据文件不存在: {args.data_file}')
        return
    
    # 加载JSON数据
    print(f'正在加载数据文件: {args.data_file}')
    json_data = load_json_data(args.data_file)
    
    if not json_data:
        print('错误：没有找到有效的JSON数据')
        return
    
    total_frames = len(json_data)
    max_frames = args.max_frames or total_frames
    actual_frames = min(total_frames, max_frames)
    
    print('='*60)
    print('SPS数据回放')
    print('='*60)
    print(f'URL: {args.url}')
    print(f'设备: {args.device}')
    print(f'数据文件: {args.data_file}')
    print(f'总帧数: {total_frames}')
    print(f'回放帧数: {actual_frames}')
    print(f'间隔: {args.interval}秒')
    if args.normalize:
        print(f'归一化: 是 ({args.normalize_method}) - 范围: [{args.min_range}, {args.max_range}] - 对数缩放: {args.log_scale}')
    else:
        print(f'归一化: 否')
    print('='*60)
    print()
    
    success_count = 0
    fail_count = 0
    
    for i in range(actual_frames):
        success, result = push_frame_from_json(args.url, args.token, args.device, json_data[i], i, 
                                             args.normalize, args.normalize_method, 
                                             args.min_range, args.max_range, args.log_scale)
        
        if success:
            success_count += 1
            status = 'OK'
        else:
            fail_count += 1
            status = 'FAIL'
        
        print(f'[{i+1:3d}/{actual_frames}] {status} seq={i:4d} | {result}')
        
        if i < actual_frames - 1:
            time.sleep(args.interval)
    
    print()
    print('='*60)
    print(f'完成：成功 {success_count}/{actual_frames}，失败 {fail_count}')
    print('='*60)


if __name__ == '__main__':
    main()




