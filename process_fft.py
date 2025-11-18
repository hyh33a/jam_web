#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
FFT处理脚本
对IQ数据进行FFT处理，生成频谱数据
"""
import numpy as np
import os
import json
from datetime import datetime
import matplotlib.pyplot as plt
from scipy import signal

def load_iq_data(filename):
    """加载IQ数据"""
    with open(filename, 'r') as f:
        data = json.load(f)
    
    iq_real = np.array(data['iq_real'])
    iq_imag = np.array(data['iq_imag'])
    iq_data = iq_real + 1j * iq_imag
    
    return iq_data, data

def apply_window(iq_data, window_type='hann'):
    """应用窗函数"""
    if window_type == 'hann':
        window = signal.windows.hann(len(iq_data))
    elif window_type == 'hamming':
        window = signal.windows.hamming(len(iq_data))
    elif window_type == 'blackman':
        window = signal.windows.blackman(len(iq_data))
    else:
        window = np.ones(len(iq_data))
    
    return iq_data * window

def compute_fft(iq_data, sample_rate):
    """计算FFT"""
    # 应用窗函数
    windowed_data = apply_window(iq_data, 'hann')
    
    # 计算FFT
    fft_data = np.fft.fft(windowed_data)
    fft_data = np.fft.fftshift(fft_data)  # 将零频率移到中心
    
    # 计算频率轴
    freqs = np.fft.fftshift(np.fft.fftfreq(len(iq_data), 1/sample_rate))
    
    # 计算功率谱密度
    psd = np.abs(fft_data)**2
    
    return freqs, psd, fft_data

def process_channel_fft(channel_file, output_dir):
    """处理单个频道的FFT"""
    print(f"处理文件: {channel_file}")
    
    # 加载IQ数据
    iq_data, metadata = load_iq_data(channel_file)
    sample_rate = metadata['sample_rate']
    freq_center = metadata['frequency_center']
    
    # 计算FFT
    freqs, psd, fft_data = compute_fft(iq_data, sample_rate)
    
    # 将频率轴转换为相对于中心频率的偏移
    freq_offset = freqs  # 相对于中心频率的偏移
    freq_absolute = freq_center + freqs  # 绝对频率
    
    # 保存FFT结果
    fft_result = {
        'frequency_center': freq_center,
        'sample_rate': sample_rate,
        'num_samples': len(iq_data),
        'frequency_offset': freq_offset.tolist(),
        'frequency_absolute': freq_absolute.tolist(),
        'psd': psd.tolist(),
        'fft_real': fft_data.real.tolist(),
        'fft_imag': fft_data.imag.tolist(),
        'processed_at': datetime.now().isoformat()
    }
    
    # 保存到文件
    base_name = os.path.splitext(os.path.basename(channel_file))[0]
    output_file = os.path.join(output_dir, f'{base_name}_fft.json')
    
    with open(output_file, 'w') as f:
        json.dump(fft_result, f, indent=2)
    
    print(f"  FFT完成，保存到: {output_file}")
    print(f"  频率范围: {freq_absolute.min()/1e9:.3f} - {freq_absolute.max()/1e9:.3f} GHz")
    print(f"  PSD最大值: {psd.max():.2f}")
    
    return fft_result

def main():
    """主函数"""
    # 输入和输出目录
    input_dir = 'data_IQ'
    output_dir = 'data_IQ/fft_results'
    
    # 创建输出目录
    os.makedirs(output_dir, exist_ok=True)
    
    print("开始FFT处理...")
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
    for iq_file in sorted(iq_files):
        try:
            fft_result = process_channel_fft(iq_file, output_dir)
            all_fft_results.append(fft_result)
        except Exception as e:
            print(f"处理文件 {iq_file} 时出错: {e}")
    
    # 保存汇总信息
    summary = {
        'num_channels': len(all_fft_results),
        'processed_files': [os.path.basename(f) for f in iq_files],
        'output_directory': output_dir,
        'processed_at': datetime.now().isoformat()
    }
    
    with open(os.path.join(output_dir, 'fft_summary.json'), 'w') as f:
        json.dump(summary, f, indent=2)
    
    print("-" * 50)
    print(f"FFT处理完成！")
    print(f"处理文件数: {len(all_fft_results)}")
    print(f"输出目录: {output_dir}")

if __name__ == '__main__':
    main()
