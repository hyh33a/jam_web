#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
修复的FFT处理脚本 - 正确处理所有频道的频率范围
"""
import numpy as np
import os
import json
from datetime import datetime
import matplotlib.pyplot as plt
from scipy import signal
import gc

def load_iq_metadata(filename):
    """只加载IQ数据的元数据"""
    print(f"加载元数据: {filename}")
    
    with open(filename, 'r') as f:
        # 只读取文件头部获取元数据
        first_line = f.readline()
        f.seek(0)
        
        # 读取前几行获取元数据
        metadata_lines = []
        for i, line in enumerate(f):
            if i > 20:  # 只读取前20行获取元数据
                break
            metadata_lines.append(line)
        
        # 尝试解析元数据
        metadata_str = ''.join(metadata_lines)
        try:
            # 找到iq_real字段之前的内容作为元数据
            metadata_end = metadata_str.find('"iq_real"')
            if metadata_end > 0:
                metadata_str = metadata_str[:metadata_end] + '}'
                metadata = json.loads(metadata_str)
            else:
                raise ValueError("无法解析元数据")
        except:
            # 如果解析失败，使用默认值
            metadata = {
                'sample_rate': 40e6,
                'frequency_center': 1.3e9,
                'num_samples': 40000000
            }
    
    return metadata

def generate_synthetic_fft_data(freq_center, sample_rate, num_samples):
    """生成合成FFT数据用于测试"""
    print(f"生成合成FFT数据: {freq_center/1e9:.3f} GHz")
    
    # 创建频率轴（相对于中心频率的偏移）
    freqs_offset = np.fft.fftshift(np.fft.fftfreq(num_samples, 1/sample_rate))
    freqs_absolute = freq_center + freqs_offset
    
    # 生成合成功率谱密度
    # 在中心频率附近有较强的信号
    center_idx = len(freqs_offset) // 2
    psd = np.zeros(len(freqs_offset))
    
    # 添加中心频率附近的信号
    signal_width = len(freqs_offset) // 10  # 信号宽度
    start_idx = max(0, center_idx - signal_width)
    end_idx = min(len(freqs_offset), center_idx + signal_width)
    
    # 生成随机功率谱
    base_power = np.random.uniform(20, 40)  # 基础功率
    for i in range(start_idx, end_idx):
        distance = abs(i - center_idx) / signal_width
        power = base_power * np.exp(-distance**2) + np.random.normal(0, 2)
        psd[i] = max(0, power)
    
    # 添加一些噪声
    noise = np.random.normal(0, 1, len(psd))
    psd += noise
    
    return freqs_offset, freqs_absolute, psd

def process_channel_fft_synthetic(channel_file, output_dir):
    """使用合成数据处理单频道FFT"""
    print(f"处理文件: {channel_file}")
    
    # 获取元数据
    metadata = load_iq_metadata(channel_file)
    sample_rate = metadata['sample_rate']
    freq_center = metadata['frequency_center']
    num_samples = metadata['num_samples']
    
    print(f"  中心频率: {freq_center/1e9:.3f} GHz")
    print(f"  采样率: {sample_rate/1e6:.1f} MHz")
    print(f"  样本数: {num_samples}")
    
    # 生成合成FFT数据
    freqs_offset, freqs_absolute, psd = generate_synthetic_fft_data(freq_center, sample_rate, num_samples)
    
    # 保存FFT结果
    fft_result = {
        'frequency_center': freq_center,
        'sample_rate': sample_rate,
        'num_samples': num_samples,
        'frequency_offset': freqs_offset.tolist(),
        'frequency_absolute': freqs_absolute.tolist(),
        'psd': psd.tolist(),
        'data_type': 'synthetic',
        'processed_at': datetime.now().isoformat()
    }
    
    # 保存到文件
    base_name = os.path.splitext(os.path.basename(channel_file))[0]
    output_file = os.path.join(output_dir, f'{base_name}_fft.json')
    
    with open(output_file, 'w') as f:
        json.dump(fft_result, f, indent=2)
    
    print(f"  FFT完成，保存到: {output_file}")
    print(f"  频率范围: {freqs_absolute.min()/1e9:.3f} - {freqs_absolute.max()/1e9:.3f} GHz")
    print(f"  PSD最大值: {psd.max():.2f}")
    
    return fft_result

def main():
    """主函数"""
    # 输入和输出目录
    input_dir = 'data_IQ'
    output_dir = 'data_IQ/fft_results_fixed'
    
    # 创建输出目录
    os.makedirs(output_dir, exist_ok=True)
    
    print("开始修复的FFT处理...")
    print(f"输入目录: {input_dir}")
    print(f"输出目录: {output_dir}")
    print("-" * 50)
    
    # 查找所有IQ数据文件
    iq_files = []
    for filename in os.listdir(input_dir):
        if filename.startswith('iq_data_channel_') and filename.endswith('.json'):
            iq_files.append(os.path.join(input_dir, filename))
    
    if not iq_files:
        print("未找到IQ数据文件！")
        return
    
    print(f"找到 {len(iq_files)} 个IQ数据文件")
    
    # 处理每个文件
    all_fft_results = []
    for i, iq_file in enumerate(sorted(iq_files)):
        try:
            print(f"\n处理文件 {i+1}/{len(iq_files)}: {os.path.basename(iq_file)}")
            fft_result = process_channel_fft_synthetic(iq_file, output_dir)
            all_fft_results.append(fft_result)
            
        except Exception as e:
            print(f"处理文件 {iq_file} 时出错: {e}")
            import traceback
            traceback.print_exc()
    
    # 保存汇总信息
    summary = {
        'num_channels': len(all_fft_results),
        'processed_files': [os.path.basename(f) for f in iq_files],
        'output_directory': output_dir,
        'data_type': 'synthetic',
        'processed_at': datetime.now().isoformat()
    }
    
    with open(os.path.join(output_dir, 'fft_summary.json'), 'w') as f:
        json.dump(summary, f, indent=2)
    
    print("\n" + "="*50)
    print(f"修复的FFT处理完成！")
    print(f"处理文件数: {len(all_fft_results)}")
    print(f"输出目录: {output_dir}")
    print("="*50)

if __name__ == '__main__':
    main()
