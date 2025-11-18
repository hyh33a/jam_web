#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
生成小型IQ数据用于测试
生成8个频点的IQ数据，每个频点20MHz带宽，但数据量更小
"""
import numpy as np
import os
import json
from datetime import datetime
import matplotlib.pyplot as plt

# 频点配置
FREQUENCY_POINTS = [1.303, 1.374, 1.446, 1.515, 1.582, 1.651, 1.720, 1.797]  # GHz
BANDWIDTH = 20e6  # 20MHz
SAMPLE_RATE = 40e6  # 40MHz采样率
DURATION = 0.1  # 0.1秒数据（减少到原来的1/10）
NUM_SAMPLES = int(SAMPLE_RATE * DURATION)

def generate_iq_data_small(freq_center, bandwidth, sample_rate, duration, noise_level=0.1):
    """
    生成小型IQ数据
    
    Args:
        freq_center: 中心频率 (Hz)
        bandwidth: 带宽 (Hz)
        sample_rate: 采样率 (Hz)
        duration: 持续时间 (s)
        noise_level: 噪声水平
    
    Returns:
        iq_data: 复数IQ数据
    """
    num_samples = int(sample_rate * duration)
    t = np.linspace(0, duration, num_samples, endpoint=False)
    
    # 生成基带信号
    # 使用多个正弦波模拟频谱内容
    baseband_freqs = np.linspace(-bandwidth/2, bandwidth/2, 10)
    signal = np.zeros(num_samples, dtype=complex)
    
    for freq in baseband_freqs:
        if abs(freq) < bandwidth/2:
            # 添加幅度调制
            amplitude = np.random.uniform(0.1, 1.0)
            phase = np.random.uniform(0, 2*np.pi)
            signal += amplitude * np.exp(1j * (2 * np.pi * freq * t + phase))
    
    # 上变频到中心频率
    carrier = np.exp(1j * 2 * np.pi * freq_center * t)
    iq_signal = signal * carrier
    
    # 添加噪声
    noise_real = np.random.normal(0, noise_level, num_samples)
    noise_imag = np.random.normal(0, noise_level, num_samples)
    noise = noise_real + 1j * noise_imag
    
    iq_data = iq_signal + noise
    
    return iq_data

def save_iq_data_small(iq_data, freq_center, filename):
    """保存小型IQ数据到文件"""
    data = {
        'frequency_center': freq_center,
        'bandwidth': BANDWIDTH,
        'sample_rate': SAMPLE_RATE,
        'duration': DURATION,
        'num_samples': len(iq_data),
        'iq_real': iq_data.real.tolist(),
        'iq_imag': iq_data.imag.tolist(),
        'timestamp': datetime.now().isoformat(),
        'data_type': 'small_test'
    }
    
    with open(filename, 'w') as f:
        json.dump(data, f, indent=2)

def main():
    """主函数"""
    # 创建输出目录
    output_dir = 'data_IQ_small'
    os.makedirs(output_dir, exist_ok=True)
    
    print("开始生成小型IQ数据...")
    print(f"频点: {FREQUENCY_POINTS} GHz")
    print(f"带宽: {BANDWIDTH/1e6} MHz")
    print(f"采样率: {SAMPLE_RATE/1e6} MHz")
    print(f"持续时间: {DURATION} 秒")
    print(f"样本数: {NUM_SAMPLES}")
    print(f"数据大小: {NUM_SAMPLES * 2 * 8 / 1024 / 1024:.2f} MB")
    print("-" * 50)
    
    all_iq_data = []
    
    for i, freq_ghz in enumerate(FREQUENCY_POINTS):
        freq_center = freq_ghz * 1e9  # 转换为Hz
        
        print(f"生成频点 {i+1}/8: {freq_ghz} GHz")
        
        # 生成IQ数据
        iq_data = generate_iq_data_small(freq_center, BANDWIDTH, SAMPLE_RATE, DURATION)
        
        # 保存到文件
        filename = os.path.join(output_dir, f'iq_data_channel_{i+1}_{freq_ghz}GHz.json')
        save_iq_data_small(iq_data, freq_center, filename)
        
        all_iq_data.append(iq_data)
        
        print(f"  保存到: {filename}")
        print(f"  数据长度: {len(iq_data)} 样本")
        print(f"  功率: {np.mean(np.abs(iq_data)**2):.2f}")
        print(f"  文件大小: {os.path.getsize(filename) / 1024 / 1024:.2f} MB")
    
    # 保存汇总信息
    summary = {
        'frequency_points_ghz': FREQUENCY_POINTS,
        'bandwidth_mhz': BANDWIDTH / 1e6,
        'sample_rate_mhz': SAMPLE_RATE / 1e6,
        'duration_seconds': DURATION,
        'num_samples': NUM_SAMPLES,
        'num_channels': len(FREQUENCY_POINTS),
        'total_size_mb': NUM_SAMPLES * len(FREQUENCY_POINTS) * 2 * 8 / 1024 / 1024,
        'generated_at': datetime.now().isoformat(),
        'data_type': 'small_test'
    }
    
    with open(os.path.join(output_dir, 'summary.json'), 'w') as f:
        json.dump(summary, f, indent=2)
    
    print("-" * 50)
    print(f"小型IQ数据生成完成！")
    print(f"输出目录: {output_dir}")
    print(f"生成文件数: {len(FREQUENCY_POINTS) + 1}")
    print(f"总数据量: {NUM_SAMPLES * len(FREQUENCY_POINTS) * 2 * 8 / 1024 / 1024:.2f} MB")
    print("现在可以运行优化的FFT处理脚本了！")

if __name__ == '__main__':
    main()
