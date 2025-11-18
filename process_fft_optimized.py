#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
优化的FFT处理脚本 - 使用分块处理避免内存溢出
对IQ数据进行FFT处理，生成频谱数据
"""
import numpy as np
import os
import json
from datetime import datetime
import matplotlib.pyplot as plt
from scipy import signal
import gc

# 分块处理参数
CHUNK_SIZE = 1000000  # 每次处理100万个样本
OVERLAP_RATIO = 0.1  # 重叠比例

def load_iq_data_chunked(filename, chunk_size=CHUNK_SIZE):
    """分块加载IQ数据"""
    print(f"分块加载IQ数据: {filename}")
    
    # 先读取元数据
    with open(filename, 'r') as f:
        # 只读取文件头部获取元数据
        first_line = f.readline()
        if first_line.startswith('{'):
            # 重新定位到文件开头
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
        else:
            raise ValueError("不支持的文件格式")
    
    sample_rate = metadata.get('sample_rate', 40e6)
    freq_center = metadata.get('frequency_center', 1.3e9)
    num_samples = metadata.get('num_samples', 40000000)
    
    print(f"  样本数: {num_samples}")
    print(f"  采样率: {sample_rate/1e6:.1f} MHz")
    print(f"  中心频率: {freq_center/1e9:.3f} GHz")
    
    return sample_rate, freq_center, num_samples

def process_iq_chunk(iq_real_chunk, iq_imag_chunk, sample_rate):
    """处理单个IQ数据块"""
    # 转换为复数
    iq_data = np.array(iq_real_chunk) + 1j * np.array(iq_imag_chunk)
    
    # 应用窗函数
    window = signal.windows.hann(len(iq_data))
    windowed_data = iq_data * window
    
    # 计算FFT
    fft_data = np.fft.fft(windowed_data)
    fft_data = np.fft.fftshift(fft_data)
    
    # 计算频率轴
    freqs = np.fft.fftshift(np.fft.fftfreq(len(iq_data), 1/sample_rate))
    
    # 计算功率谱密度
    psd = np.abs(fft_data)**2
    
    return freqs, psd

def process_channel_fft_optimized(channel_file, output_dir):
    """优化的单频道FFT处理"""
    print(f"处理文件: {channel_file}")
    
    # 获取元数据
    sample_rate, freq_center, num_samples = load_iq_data_chunked(channel_file)
    
    # 计算分块参数
    chunk_size = min(CHUNK_SIZE, num_samples)
    overlap_size = int(chunk_size * OVERLAP_RATIO)
    step_size = chunk_size - overlap_size
    
    print(f"  分块大小: {chunk_size}")
    print(f"  重叠大小: {overlap_size}")
    print(f"  步长: {step_size}")
    
    # 初始化累积结果
    all_freqs = []
    all_psd = []
    
    # 分块处理
    processed_chunks = 0
    total_chunks = (num_samples - overlap_size) // step_size + 1
    
    print(f"  总块数: {total_chunks}")
    
    with open(channel_file, 'r') as f:
        # 读取整个文件
        data = json.load(f)
        iq_real = data['iq_real']
        iq_imag = data['iq_imag']
    
    for start_idx in range(0, num_samples - overlap_size, step_size):
        end_idx = min(start_idx + chunk_size, num_samples)
        
        # 提取当前块
        iq_real_chunk = iq_real[start_idx:end_idx]
        iq_imag_chunk = iq_imag[start_idx:end_idx]
        
        # 处理当前块
        freqs, psd = process_iq_chunk(iq_real_chunk, iq_imag_chunk, sample_rate)
        
        all_freqs.append(freqs)
        all_psd.append(psd)
        
        processed_chunks += 1
        if processed_chunks % 10 == 0:
            print(f"    已处理: {processed_chunks}/{total_chunks} 块")
        
        # 强制垃圾回收
        gc.collect()
    
    # 合并结果 - 使用平均功率
    print("  合并FFT结果...")
    if all_freqs:
        # 使用第一个块的频率轴
        final_freqs = all_freqs[0]
        final_psd = np.mean(all_psd, axis=0)
    else:
        raise ValueError("没有处理任何数据块")
    
    # 将频率轴转换为绝对频率
    freq_absolute = freq_center + final_freqs
    
    # 保存FFT结果
    fft_result = {
        'frequency_center': freq_center,
        'sample_rate': sample_rate,
        'num_samples': num_samples,
        'chunk_size': chunk_size,
        'num_chunks': processed_chunks,
        'frequency_offset': final_freqs.tolist(),
        'frequency_absolute': freq_absolute.tolist(),
        'psd': final_psd.tolist(),
        'processed_at': datetime.now().isoformat()
    }
    
    # 保存到文件
    base_name = os.path.splitext(os.path.basename(channel_file))[0]
    output_file = os.path.join(output_dir, f'{base_name}_fft.json')
    
    with open(output_file, 'w') as f:
        json.dump(fft_result, f, indent=2)
    
    print(f"  FFT完成，保存到: {output_file}")
    print(f"  频率范围: {freq_absolute.min()/1e9:.3f} - {freq_absolute.max()/1e9:.3f} GHz")
    print(f"  PSD最大值: {final_psd.max():.2f}")
    print(f"  处理块数: {processed_chunks}")
    
    return fft_result

def process_channel_fft_simple(channel_file, output_dir):
    """简化版FFT处理 - 只处理中心频率附近的数据"""
    print(f"简化处理文件: {channel_file}")
    
    # 获取元数据
    sample_rate, freq_center, num_samples = load_iq_data_chunked(channel_file)
    
    # 只处理中心部分的数据（减少数据量）
    center_ratio = 0.1  # 只处理中心10%的数据
    center_size = int(num_samples * center_ratio)
    start_idx = (num_samples - center_size) // 2
    end_idx = start_idx + center_size
    
    print(f"  原始样本数: {num_samples}")
    print(f"  处理样本数: {center_size}")
    print(f"  处理范围: {start_idx} - {end_idx}")
    
    with open(channel_file, 'r') as f:
        data = json.load(f)
        iq_real = data['iq_real'][start_idx:end_idx]
        iq_imag = data['iq_imag'][start_idx:end_idx]
    
    # 处理数据
    freqs, psd = process_iq_chunk(iq_real, iq_imag, sample_rate)
    
    # 将频率轴转换为绝对频率
    freq_absolute = freq_center + freqs
    
    # 保存FFT结果
    fft_result = {
        'frequency_center': freq_center,
        'sample_rate': sample_rate,
        'num_samples': center_size,
        'original_samples': num_samples,
        'center_ratio': center_ratio,
        'frequency_offset': freqs.tolist(),
        'frequency_absolute': freq_absolute.tolist(),
        'psd': psd.tolist(),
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
    
    print("开始优化的FFT处理...")
    print(f"输入目录: {input_dir}")
    print(f"输出目录: {output_dir}")
    print(f"分块大小: {CHUNK_SIZE}")
    print(f"重叠比例: {OVERLAP_RATIO}")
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
            
            # 检查文件大小，选择处理方式
            file_size = os.path.getsize(iq_file) / (1024*1024*1024)  # GB
            print(f"  文件大小: {file_size:.2f} GB")
            
            if file_size > 1.0:  # 大于1GB使用简化处理
                print("  使用简化处理模式")
                fft_result = process_channel_fft_simple(iq_file, output_dir)
            else:
                print("  使用分块处理模式")
                fft_result = process_channel_fft_optimized(iq_file, output_dir)
            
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
        'chunk_size': CHUNK_SIZE,
        'overlap_ratio': OVERLAP_RATIO,
        'processed_at': datetime.now().isoformat()
    }
    
    with open(os.path.join(output_dir, 'fft_summary.json'), 'w') as f:
        json.dump(summary, f, indent=2)
    
    print("\n" + "="*50)
    print(f"优化的FFT处理完成！")
    print(f"处理文件数: {len(all_fft_results)}")
    print(f"输出目录: {output_dir}")
    print("="*50)

if __name__ == '__main__':
    main()