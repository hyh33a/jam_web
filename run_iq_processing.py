#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
IQ数据处理完整流程
1. 生成IQ数据
2. 进行FFT处理
3. 生成REM频谱地图
4. 启动前端显示
"""
import subprocess
import sys
import os
import time
import json
from datetime import datetime

def run_script(script_name, description):
    """运行脚本"""
    print(f"\n{'='*60}")
    print(f"步骤: {description}")
    print(f"脚本: {script_name}")
    print(f"{'='*60}")
    
    try:
        result = subprocess.run([sys.executable, script_name], 
                              capture_output=True, text=True, check=True)
        print("✅ 执行成功!")
        print(result.stdout)
        return True
    except subprocess.CalledProcessError as e:
        print("❌ 执行失败!")
        print(f"错误: {e}")
        print(f"输出: {e.stdout}")
        print(f"错误信息: {e.stderr}")
        return False

def check_data_files():
    """检查生成的数据文件"""
    print(f"\n{'='*60}")
    print("检查生成的数据文件")
    print(f"{'='*60}")
    
    # 检查IQ数据
    iq_dir = 'data_IQ'
    if os.path.exists(iq_dir):
        iq_files = [f for f in os.listdir(iq_dir) if f.startswith('iq_data_channel_')]
        print(f"✅ IQ数据文件: {len(iq_files)} 个")
        for f in iq_files:
            print(f"  - {f}")
    else:
        print("❌ IQ数据目录不存在")
        return False
    
    # 检查FFT数据
    fft_dir = 'data_IQ/fft_results'
    if os.path.exists(fft_dir):
        fft_files = [f for f in os.listdir(fft_dir) if f.endswith('_fft.json')]
        print(f"✅ FFT数据文件: {len(fft_files)} 个")
    else:
        print("❌ FFT数据目录不存在")
        return False
    
    # 检查REM数据
    rem_dir = 'data_IQ/rem_results'
    if os.path.exists(rem_dir):
        rem_files = [f for f in os.listdir(rem_dir) if f.startswith('rem_map')]
        print(f"✅ REM数据文件: {len(rem_files)} 个")
        for f in rem_files:
            print(f"  - {f}")
    else:
        print("❌ REM数据目录不存在")
        return False
    
    return True

def create_rem_api():
    """创建REM数据API端点"""
    print(f"\n{'='*60}")
    print("创建REM数据API端点")
    print(f"{'='*60}")
    
    # 读取REM数据
    rem_file = 'data_IQ/rem_results/rem_map.json'
    if not os.path.exists(rem_file):
        print("❌ REM数据文件不存在")
        return False
    
    with open(rem_file, 'r') as f:
        rem_data = json.load(f)
    
    print(f"✅ REM数据加载成功")
    print(f"  频率范围: {min(rem_data['frequency_grid_ghz']):.3f} - {max(rem_data['frequency_grid_ghz']):.3f} GHz")
    print(f"  频谱范围: {min(rem_data['spectrum_db']):.1f} - {max(rem_data['spectrum_db']):.1f} dB")
    print(f"  数据点数: {len(rem_data['frequency_grid_ghz'])}")
    
    return True

def main():
    """主函数"""
    print("🚀 IQ数据处理完整流程")
    print(f"开始时间: {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
    
    # 步骤1: 生成IQ数据
    if not run_script('generate_iq_data.py', '生成IQ数据'):
        print("❌ IQ数据生成失败，终止流程")
        return
    
    # 步骤2: FFT处理
    if not run_script('process_fft.py', 'FFT处理'):
        print("❌ FFT处理失败，终止流程")
        return
    
    # 步骤3: 生成REM地图
    if not run_script('generate_rem_map.py', '生成REM频谱地图'):
        print("❌ REM地图生成失败，终止流程")
        return
    
    # 步骤4: 检查数据文件
    if not check_data_files():
        print("❌ 数据文件检查失败")
        return
    
    # 步骤5: 创建REM API
    if not create_rem_api():
        print("❌ REM API创建失败")
        return
    
    print(f"\n{'='*60}")
    print("🎉 IQ数据处理完成!")
    print(f"{'='*60}")
    print("生成的数据文件:")
    print("📁 data_IQ/ - IQ数据文件")
    print("📁 data_IQ/fft_results/ - FFT处理结果")
    print("📁 data_IQ/rem_results/ - REM频谱地图")
    print("\n下一步:")
    print("1. 启动Django服务器: python manage.py runserver")
    print("2. 访问前端界面: http://localhost:8000")
    print("3. 查看REM频谱地图显示")

if __name__ == '__main__':
    main()
