#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
FastAPI服务器测试示例
测试FastAPIServer的基本功能
"""

import os
import sys
import time
import threading

# 添加项目根目录到Python路径
current_dir = os.path.dirname(os.path.abspath(__file__))
project_root = os.path.dirname(os.path.dirname(current_dir))
sys.path.insert(0, project_root)

from eeg_music.server.FastAPIServer import FastAPIServer, run_fastapi_server_thread

def test_fastapi_server():
    """测试FastAPI服务器基本功能"""
    print("=" * 60)
    print("🚀 启动FastAPI服务器测试")
    print("=" * 60)
    
    # 创建FastAPI服务器实例
    server = FastAPIServer()
    
    print(f"✅ FastAPI服务器实例创建成功")
    print(f"📊 连接管理器: {server.manager}")
    print(f"🎵 音乐录制器: {server.music_recorder}")
    print(f"🎶 音乐播放器: {server.music_player}")
    print(f"🤖 DeepSeek可用: {server.deepseek_reader is not None}")
    
    # 测试基本方法
    print("\n" + "=" * 40)
    print("📋 测试基本方法")
    print("=" * 40)
    
    # 测试录制状态
    print(f"🎯 当前录制状态: {server.get_recording_state()}")
    print(f"📹 是否正在录制: {server.is_recording_active()}")
    
    # 测试session name更新
    test_session = "测试会话"
    result = server.update_session_name(test_session)
    print(f"📝 更新session name '{test_session}': {'成功' if result else '失败'}")
    
    # 测试visualization路径
    viz_path = server.get_visualization_path()
    print(f"🖼️ 可视化路径: {viz_path}")
    print(f"📁 路径存在: {os.path.exists(viz_path)}")
    
    print("\n" + "=" * 40)
    print("🌐 启动服务器")
    print("=" * 40)
    print("FastAPI服务器将在 http://localhost:5501 启动")
    print("WebSocket端点: ws://localhost:5501/ws")
    print("按 Ctrl+C 停止服务器")
    print("=" * 40)
    
    try:
        # 启动服务器
        server.run(None, None)
    except KeyboardInterrupt:
        print("\n✅ FastAPI服务器已停止")
    except Exception as e:
        print(f"❌ 服务器错误: {e}")
        import traceback
        traceback.print_exc()

def test_server_in_thread():
    """在单独线程中测试服务器"""
    print("=" * 60)
    print("🧵 在单独线程中启动FastAPI服务器测试")
    print("=" * 60)
    
    # 模拟数据读取器（None，用于测试）
    arduino_reader = None
    mindwave_reader = None
    
    # 在单独线程中启动服务器
    server_thread = threading.Thread(
        target=run_fastapi_server_thread,
        args=(arduino_reader, mindwave_reader),
        daemon=True
    )
    
    print("🚀 启动服务器线程...")
    server_thread.start()
    
    print("⏰ 服务器运行中，等待10秒...")
    print("可以在浏览器中访问: http://localhost:5501")
    
    try:
        time.sleep(10)
        print("✅ 线程测试完成")
    except KeyboardInterrupt:
        print("\n✅ 线程测试被中断")

def main():
    """主函数"""
    print("FastAPI服务器测试程序")
    print("选择测试模式:")
    print("1. 直接启动服务器 (推荐)")
    print("2. 线程中启动服务器")
    
    try:
        choice = input("请选择 (1 或 2): ").strip()
        
        if choice == "1":
            test_fastapi_server()
        elif choice == "2":
            test_server_in_thread()
        else:
            print("❌ 无效选择，默认启动直接模式")
            test_fastapi_server()
            
    except KeyboardInterrupt:
        print("\n✅ 测试程序已退出")
    except Exception as e:
        print(f"❌ 测试程序错误: {e}")
        import traceback
        traceback.print_exc()

if __name__ == "__main__":
    main() 