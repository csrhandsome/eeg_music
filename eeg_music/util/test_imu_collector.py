#!/usr/bin/env python3
"""
IMU数据收集器测试脚本
用于收集用户动作数据并优化触发条件
"""

import time
import asyncio
import threading
from eeg_music.util.ImuDataCollector import ImuDataCollector


def simple_collection_test():
    """简单的数据收集测试"""
    print("=== 简单IMU数据收集测试 ===")
    print("这个测试将帮助您:")
    print("1. 连接ESP32设备")
    print("2. 收集15秒的IMU数据")
    print("3. 在您做动作时手动标记触发点")
    print("4. 分析数据并生成优化的触发条件")
    print()
    
    # 创建收集器
    collector = ImuDataCollector()
    
    print("准备开始收集...")
    input("请确保ESP32已连接，然后按Enter键开始...")
    
    # 开始收集
    collector.start_collection(duration=15, description="用户动作模式学习")
    
    print("\n数据收集已开始！")
    print("现在请执行您想要作为触发动作的手势，比如:")
    print("- 向下快速挥手")
    print("- 向左/右快速移动")
    print("- 上下颠簸动作")
    print()
    print("在您每次做完一个动作后，立即输入任意字符并按Enter来标记:")
    
    # 收集用户标记
    start_time = time.time()
    trigger_count = 0
    
    try:
        while collector.collection_active and (time.time() - start_time) < 15:
            elapsed = time.time() - start_time
            remaining = 15 - elapsed
            print(f"\r时间剩余: {remaining:.1f}s | 已标记触发: {trigger_count} 次", end="", flush=True)
            
            # 检查是否有用户输入
            try:
                import select
                import sys
                if select.select([sys.stdin], [], [], 0.1) == ([sys.stdin], [], []):
                    user_input = sys.stdin.readline().strip()
                    if user_input:
                        trigger_count += 1
                        collector.mark_trigger(f"用户动作 {trigger_count}")
                        print(f"\n✓ 第{trigger_count}个触发点已标记!")
            except:
                # Windows系统的简化版本
                time.sleep(0.5)
                
    except KeyboardInterrupt:
        print("\n用户中断收集")
    
    print(f"\n\n收集完成！")
    
    # 分析数据
    if len(collector.trigger_moments) >= 2:
        print("正在分析触发模式...")
        analysis = collector.analyze_trigger_patterns()
        
        # 生成优化函数
        optimized_code = collector.generate_optimized_trigger_function()
        
        # 保存数据
        collector.save_data()
        
        # 显示如何应用结果
        print("\n" + "="*50)
        print("如何应用优化结果:")
        print("1. 将上面生成的_can_trigger函数复制到 Esp32BluetoothReader.py")
        print("2. 或者调用 apply_optimized_trigger() 方法自动应用")
        print("="*50)
        
        return collector
    else:
        print("触发样本不足，请重新收集并确保标记至少2个触发点")
        return None


def keyboard_interactive_test():
    """键盘交互式测试（需要keyboard库）"""
    try:
        import keyboard
    except ImportError:
        print("需要安装keyboard库: pip install keyboard")
        return simple_collection_test()
    
    print("=== 键盘交互式IMU数据收集 ===")
    print("按键说明:")
    print("- 按空格键: 标记触发点")
    print("- 按ESC键: 提前结束收集")
    print("- 按q键: 退出程序")
    
    collector = ImuDataCollector()
    
    input("准备开始收集，按Enter继续...")
    
    collector.start_collection(duration=20, description="键盘交互式收集")
    
    print("收集已开始！请执行动作并按空格键标记...")
    
    trigger_count = 0
    start_time = time.time()
    
    try:
        while collector.collection_active:
            elapsed = time.time() - start_time
            remaining = 20 - elapsed
            
            if remaining <= 0:
                break
                
            print(f"\r时间: {elapsed:.1f}s | 触发: {trigger_count} | 按空格标记", end="", flush=True)
            
            # 检查按键
            if keyboard.is_pressed('space'):
                trigger_count += 1
                collector.mark_trigger(f"键盘标记 {trigger_count}")
                print(f"\n✓ 触发点 {trigger_count} 已标记!")
                time.sleep(0.3)  # 防止重复触发
                
            elif keyboard.is_pressed('esc'):
                print("\n用户提前结束收集")
                break
                
            elif keyboard.is_pressed('q'):
                print("\n用户退出")
                collector.stop_collection()
                return None
                
            time.sleep(0.1)
            
    except KeyboardInterrupt:
        print("\n程序中断")
    
    collector.stop_collection()
    
    # 分析结果
    if len(collector.trigger_moments) >= 2:
        collector.analyze_trigger_patterns()
        collector.generate_optimized_trigger_function()
        collector.save_data()
        return collector
    else:
        print("触发样本不足")
        return None


def apply_optimization_to_esp32(collector, esp32_reader):
    """将优化结果应用到ESP32读取器"""
    if not collector or not collector.analysis_results:
        print("没有分析结果可以应用")
        return False
    
    rec = collector.analysis_results['recommendations']
    threshold = rec['primary_threshold']
    primary_axis = rec['primary_axis']
    
    print(f"应用优化: {primary_axis} < {threshold:.2f}")
    
    # 更新ESP32读取器的触发参数
    esp32_reader.primary_trigger_axis = primary_axis
    esp32_reader.primary_threshold = threshold
    
    # 保存原始_can_trigger方法
    original_can_trigger = esp32_reader._can_trigger
    
    # 创建优化的触发方法
    def optimized_can_trigger(self):
        current_time = time.time()
        condition_time = (current_time - self.last_trigger_time) >= self.trigger_interval
        
        # 使用学习到的主要轴和阈值
        if primary_axis == 'accel_x':
            condition_primary = self.accel_x < threshold
        elif primary_axis == 'accel_y':
            condition_primary = self.accel_y < threshold
        else:  # accel_z
            condition_primary = self.accel_z < threshold
        
        if condition_primary and condition_time:
            self.last_trigger_time = current_time
            return True
        
        return False
    
    # 绑定新方法到实例
    import types
    esp32_reader._can_trigger = types.MethodType(optimized_can_trigger, esp32_reader)
    
    print("✓ 触发条件已更新到ESP32读取器")
    return True


def main():
    """主函数"""
    print("IMU数据收集和触发优化工具")
    print("="*40)
    print("选择测试模式:")
    print("1. 简单收集测试 (推荐)")
    print("2. 键盘交互测试 (需要keyboard库)")
    print("3. 退出")
    
    choice = input("\n请选择 (1-3): ").strip()
    
    if choice == '1':
        collector = simple_collection_test()
        
    elif choice == '2':
        collector = keyboard_interactive_test()
        
    elif choice == '3':
        print("退出程序")
        return
        
    else:
        print("无效选择")
        return
    
    # 如果收集成功，询问是否测试优化后的触发
    if collector and collector.analysis_results:
        test_optimized = input("\n是否测试优化后的触发条件? (y/n): ").strip().lower()
        if test_optimized == 'y':
            print("创建新的ESP32读取器实例进行测试...")
            from eeg_music.reader.Esp32BluetoothReader import Esp32BluetoothReader
            test_esp32 = Esp32BluetoothReader()
            
            if apply_optimization_to_esp32(collector, test_esp32):
                print("优化已应用！您现在可以在应用程序中使用优化后的触发条件。")
            
    print("\n测试完成！")


if __name__ == "__main__":
    main()