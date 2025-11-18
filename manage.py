#!/usr/bin/env python
"""Django 的命令行管理工具，用于执行管理任务。"""
import os
import sys


def main():
    """运行管理任务。"""
    os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'sps_visualization.settings')
    try:
        from django.core.management import execute_from_command_line
    except ImportError as exc:
        raise ImportError(
            "无法导入 Django。"
        ) from exc
    execute_from_command_line(sys.argv)

if __name__ == '__main__':
    main()

