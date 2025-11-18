#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
REM频谱地图生成脚本
使用插值算法生成频谱地图
"""
import numpy as np
import os
import json
from datetime import datetime
import matplotlib.pyplot as plt
from scipy.interpolate import griddata, RBFInterpolator
from scipy.ndimage import gaussian_filter

def load_fft_data(fft_dir):
    """加载所有FFT数据"""
    fft_files = []
    for filename in os.listdir(fft_dir):
        if filename.endswith('_fft.json'):
            fft_files.append(os.path.join(fft_dir, filename))
    
    all_data = []
    for fft_file in sorted(fft_files):
        with open(fft_file, 'r') as f:
            data = json.load(f)
        all_data.append(data)
    
    return all_data

def create_frequency_grid(freq_points, bandwidth, num_points=100):
    """创建频率网格"""
    freq_min = min(freq_points) - bandwidth/2
    freq_max = max(freq_points) + bandwidth/2
    
    freq_grid = np.linspace(freq_min, freq_max, num_points)
    return freq_grid

def interpolate_spectrum(fft_data_list, freq_grid, method='rbf'):
    """插值生成频谱地图"""
    # 提取数据点
    freq_points = []
    power_values = []
    
    for data in fft_data_list:
        freq_center = data['frequency_center'] / 1e9  # 转换为GHz
        freqs = np.array(data['frequency_absolute']) / 1e9  # 转换为GHz
        psd = np.array(data['psd'])
        
        # 选择中心频率附近的数据点
        center_idx = len(freqs) // 2
        window_size = len(freqs) // 4  # 取中心1/4的数据
        
        start_idx = max(0, center_idx - window_size)
        end_idx = min(len(freqs), center_idx + window_size)
        
        freq_points.extend(freqs[start_idx:end_idx])
        power_values.extend(psd[start_idx:end_idx])
    
    freq_points = np.array(freq_points)
    power_values = np.array(power_values)
    
    # 对数变换
    power_db = 10 * np.log10(power_values + 1e-10)  # 避免log(0)
    
    if method == 'rbf':
        # 使用RBF插值
        rbf = RBFInterpolator(freq_points.reshape(-1, 1), power_db, 
                             kernel='thin_plate_spline', smoothing=0.1)
        interpolated = rbf(freq_grid.reshape(-1, 1)).flatten()
    elif method == 'griddata':
        # 使用griddata插值
        interpolated = griddata(freq_points, power_db, freq_grid, 
                              method='cubic', fill_value=np.nan)
    else:
        # 线性插值
        interpolated = np.interp(freq_grid, freq_points, power_db)
    
    return interpolated

def generate_rem_map(fft_data_list, output_dir):
    """生成REM频谱地图"""
    print("生成REM频谱地图...")
    
    # 提取频率点
    freq_points = []
    for data in fft_data_list:
        freq_center = data['frequency_center'] / 1e9  # GHz
        freq_points.append(freq_center)
    
    # 创建频率网格
    bandwidth = 20e6 / 1e9  # 20MHz转换为GHz
    freq_grid = create_frequency_grid(freq_points, bandwidth, num_points=200)
    
    # 插值生成频谱
    spectrum = interpolate_spectrum(fft_data_list, freq_grid, method='rbf')
    
    # 平滑处理
    spectrum_smooth = gaussian_filter(spectrum, sigma=1.0)
    
    # 创建REM地图数据
    rem_map = {
        'frequency_grid_ghz': freq_grid.tolist(),
        'spectrum_db': spectrum_smooth.tolist(),
        'frequency_points_ghz': freq_points,
        'bandwidth_mhz': 20,
        'interpolation_method': 'rbf',
        'generated_at': datetime.now().isoformat()
    }
    
    # 保存REM地图
    rem_file = os.path.join(output_dir, 'rem_map.json')
    with open(rem_file, 'w') as f:
        json.dump(rem_map, f, indent=2)
    
    print(f"REM地图保存到: {rem_file}")
    print(f"频率范围: {freq_grid.min():.3f} - {freq_grid.max():.3f} GHz")
    print(f"频谱范围: {spectrum_smooth.min():.1f} - {spectrum_smooth.max():.1f} dB")
    
    return rem_map

def plot_rem_map(rem_map, output_dir):
    """绘制REM地图"""
    freq_grid = np.array(rem_map['frequency_grid_ghz'])
    spectrum = np.array(rem_map['spectrum_db'])
    
    plt.figure(figsize=(12, 8))
    
    # 绘制频谱
    plt.subplot(2, 1, 1)
    plt.plot(freq_grid, spectrum, 'b-', linewidth=2)
    plt.xlabel('频率 (GHz)')
    plt.ylabel('功率 (dB)')
    plt.title('REM频谱地图')
    plt.grid(True, alpha=0.3)
    
    # 标记原始频点
    freq_points = rem_map['frequency_points_ghz']
    for freq in freq_points:
        plt.axvline(freq, color='r', linestyle='--', alpha=0.7)
    
    # 绘制2D热图
    plt.subplot(2, 1, 2)
    # 创建2D数据用于热图显示
    time_axis = np.linspace(0, 1, 50)  # 时间轴
    freq_2d = np.tile(freq_grid, (len(time_axis), 1))
    spectrum_2d = np.tile(spectrum, (len(time_axis), 1))
    
    # 添加一些时间变化
    for i, t in enumerate(time_axis):
        spectrum_2d[i] += 5 * np.sin(2 * np.pi * t) * np.exp(-(freq_grid - 1.5)**2 / 0.1)
    
    plt.imshow(spectrum_2d, aspect='auto', origin='lower', 
               extent=[freq_grid.min(), freq_grid.max(), 0, 1],
               cmap='jet')
    plt.colorbar(label='功率 (dB)')
    plt.xlabel('频率 (GHz)')
    plt.ylabel('时间')
    plt.title('REM频谱热图')
    
    plt.tight_layout()
    
    # 保存图片
    plot_file = os.path.join(output_dir, 'rem_map_plot.png')
    plt.savefig(plot_file, dpi=300, bbox_inches='tight')
    plt.close()
    
    print(f"REM地图图片保存到: {plot_file}")

def main():
    """主函数"""
    # 目录设置
    fft_dir = 'data_IQ/fft_results'
    output_dir = 'data_IQ/rem_results'
    
    # 创建输出目录
    os.makedirs(output_dir, exist_ok=True)
    
    print("开始生成REM频谱地图...")
    print(f"FFT数据目录: {fft_dir}")
    print(f"输出目录: {output_dir}")
    print("-" * 50)
    
    # 检查FFT数据是否存在
    if not os.path.exists(fft_dir):
        print(f"FFT数据目录不存在: {fft_dir}")
        print("请先运行 process_fft.py 生成FFT数据")
        return
    
    # 加载FFT数据
    fft_data_list = load_fft_data(fft_dir)
    if not fft_data_list:
        print("未找到FFT数据文件！")
        return
    
    print(f"加载了 {len(fft_data_list)} 个FFT数据文件")
    
    # 生成REM地图
    rem_map = generate_rem_map(fft_data_list, output_dir)
    
    # 绘制REM地图
    plot_rem_map(rem_map, output_dir)
    
    print("-" * 50)
    print("REM频谱地图生成完成！")
    print(f"输出目录: {output_dir}")

if __name__ == '__main__':
    main()
