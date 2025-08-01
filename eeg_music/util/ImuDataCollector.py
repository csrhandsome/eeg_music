import time
import asyncio
import threading
import json
import numpy as np
from datetime import datetime
from typing import List, Dict, Tuple
import matplotlib.pyplot as plt


class ImuDataCollector:
    """
    IMU数据收集器，用于分析用户动作模式并优化触发条件
    """
    
    def __init__(self, esp32_reader=None):
        """
        初始化IMU数据收集器
        
        参数:
            esp32_reader: Esp32BluetoothReader实例，如果为None会自动创建
        """
        if esp32_reader is None:
            from eeg_music.reader.Esp32BluetoothReader import Esp32BluetoothReader
            self.esp32_reader = Esp32BluetoothReader()
        else:
            self.esp32_reader = esp32_reader
            
        # 数据存储
        self.imu_data_history = []  # 所有IMU数据历史
        self.trigger_moments = []   # 用户标记的触发时刻
        self.collection_active = False
        self.analysis_results = {}
        
        # 数据分析参数
        self.collection_duration = 30  # 默认收集30秒数据
        self.sampling_rate = 50  # 假设50Hz采样率
        
    def start_collection(self, duration=30, description=""):
        """
        开始收集IMU数据
        
        参数:
            duration: 收集持续时间（秒）
            description: 本次收集的描述
        """
        print(f"开始收集IMU数据，持续{duration}秒...")
        if description:
            print(f"收集描述: {description}")
            
        self.collection_duration = duration
        self.collection_active = True
        self.imu_data_history.clear()
        self.trigger_moments.clear()
        
        # 启动ESP32连接线程
        self.esp32_thread = threading.Thread(
            target=lambda: asyncio.run(self._collection_loop()), 
            daemon=True
        )
        self.esp32_thread.start()
        
        print("数据收集已启动！")
        print("在您想要标记触发动作的时候，请调用 mark_trigger() 方法")
        print("或者按下键盘的特定键来标记触发点")
        
    async def _collection_loop(self):
        """数据收集的异步循环"""
        # 连接ESP32
        await self.esp32_reader.connect()
        
        start_time = time.time()
        while self.collection_active and (time.time() - start_time) < self.collection_duration:
            # 记录当前IMU数据
            current_data = {
                'timestamp': time.time(),
                'accel_x': self.esp32_reader.accel_x,
                'accel_y': self.esp32_reader.accel_y,
                'accel_z': self.esp32_reader.accel_z,
                'trigger_count': self.esp32_reader.trigger_count
            }
            self.imu_data_history.append(current_data)
            
            await asyncio.sleep(1/self.sampling_rate)  # 控制采样率
            
        print("数据收集完成！")
        self.collection_active = False    
    
    def mark_trigger(self, description=""):
        """
        标记一个触发时刻
        
        参数:
            description: 触发动作的描述
        """
        if not self.collection_active:
            print("警告: 数据收集未激活，无法标记触发点")
            return
            
        trigger_moment = {
            'timestamp': time.time(),
            'accel_x': self.esp32_reader.accel_x,
            'accel_y': self.esp32_reader.accel_y,
            'accel_z': self.esp32_reader.accel_z,
            'description': description
        }
        
        self.trigger_moments.append(trigger_moment)
        print(f"✓ 触发点已标记: X={trigger_moment['accel_x']:.2f}, "
              f"Y={trigger_moment['accel_y']:.2f}, Z={trigger_moment['accel_z']:.2f}")
        if description:
            print(f"  描述: {description}")
    
    def interactive_collection(self, duration=30):
        """
        交互式数据收集，用户可以通过键盘标记触发点
        """
        print("=== 交互式IMU数据收集 ===")
        print(f"收集将持续{duration}秒")
        print("在收集过程中：")
        print("- 按 SPACE 键标记触发动作")
        print("- 按 ENTER 键提前结束收集") 
        print("- 按 q 键退出")
        print("\n准备开始...")
        input("按任意键开始收集...")
        
        self.start_collection(duration, "交互式收集")
        
        # 键盘监听循环
        start_time = time.time()
        trigger_count = 0
        
        try:
            while self.collection_active and (time.time() - start_time) < duration:
                print(f"\r收集中... {time.time() - start_time:.1f}s | 已标记: {trigger_count} 个触发点", end="")
                
                # 模拟键盘输入检测（实际应用中可以使用keyboard库）
                # 这里简化为定时提示
                time.sleep(1)
                
        except KeyboardInterrupt:
            print("\n\n用户中断收集")
            
        self.collection_active = False
        print(f"\n收集完成！共收集到 {len(self.imu_data_history)} 个数据点，{len(self.trigger_moments)} 个触发点")
        
    def analyze_trigger_patterns(self):
        """
        分析触发模式，生成优化的触发条件
        """
        if len(self.trigger_moments) < 2:
            print("触发样本不足（至少需要2个），无法进行分析")
            return None
            
        print("=== 分析触发模式 ===")
        
        # 提取触发时刻的加速度数据
        trigger_x = [t['accel_x'] for t in self.trigger_moments]
        trigger_y = [t['accel_y'] for t in self.trigger_moments]
        trigger_z = [t['accel_z'] for t in self.trigger_moments]
        
        # 统计分析
        analysis = {
            'trigger_count': len(self.trigger_moments),
            'accel_x': {
                'mean': np.mean(trigger_x),
                'std': np.std(trigger_x),
                'min': np.min(trigger_x),
                'max': np.max(trigger_x),
                'median': np.median(trigger_x)
            },
            'accel_y': {
                'mean': np.mean(trigger_y),
                'std': np.std(trigger_y),
                'min': np.min(trigger_y),
                'max': np.max(trigger_y),
                'median': np.median(trigger_y)
            },
            'accel_z': {
                'mean': np.mean(trigger_z),
                'std': np.std(trigger_z),
                'min': np.min(trigger_z),
                'max': np.max(trigger_z),
                'median': np.median(trigger_z)
            }
        }
        
        # 生成推荐的触发条件
        recommendations = self._generate_trigger_recommendations(analysis)
        analysis['recommendations'] = recommendations
        
        self.analysis_results = analysis
        self._print_analysis_results(analysis)
        
        return analysis
    
    def _generate_trigger_recommendations(self, analysis):
        """
        基于分析结果生成触发条件推荐
        """
        recommendations = {}
        
        # 对每个轴分析最佳阈值
        for axis in ['accel_x', 'accel_y', 'accel_z']:
            axis_data = analysis[axis]
            
            # 方法1: 基于均值和标准差
            threshold_method1 = axis_data['mean'] - 1.5 * axis_data['std']
            
            # 方法2: 基于分位数
            threshold_method2 = axis_data['min'] + 0.2 * (axis_data['max'] - axis_data['min'])
            
            # 方法3: 基于中位数
            threshold_method3 = axis_data['median'] - 0.5 * axis_data['std']
            
            recommendations[axis] = {
                'method1_threshold': threshold_method1,
                'method2_threshold': threshold_method2, 
                'method3_threshold': threshold_method3,
                'recommended': threshold_method1,  # 默认推荐方法1
                'confidence': 'high' if axis_data['std'] < 2.0 else 'medium' if axis_data['std'] < 4.0 else 'low'
            }
        
        # 选择最佳轴作为主要触发条件
        y_confidence = recommendations['accel_y']['confidence']
        x_confidence = recommendations['accel_x']['confidence']
        z_confidence = recommendations['accel_z']['confidence']
        
        if y_confidence == 'high':
            primary_axis = 'accel_y'
        elif x_confidence == 'high':
            primary_axis = 'accel_x'
        elif z_confidence == 'high':
            primary_axis = 'accel_z'
        else:
            # 选择标准差最小的轴
            std_values = {
                'accel_y': analysis['accel_y']['std'],
                'accel_x': analysis['accel_x']['std'],
                'accel_z': analysis['accel_z']['std']
            }
            primary_axis = min(std_values, key=std_values.get)
        
        recommendations['primary_axis'] = primary_axis
        recommendations['primary_threshold'] = recommendations[primary_axis]['recommended']
        
        return recommendations
    
    def _print_analysis_results(self, analysis):
        """打印分析结果"""
        print(f"\n触发样本数量: {analysis['trigger_count']}")
        print("\n各轴加速度统计:")
        
        for axis in ['accel_x', 'accel_y', 'accel_z']:
            data = analysis[axis]
            print(f"\n{axis.upper()}:")
            print(f"  均值: {data['mean']:.2f}")
            print(f"  标准差: {data['std']:.2f}")
            print(f"  范围: {data['min']:.2f} ~ {data['max']:.2f}")
            print(f"  中位数: {data['median']:.2f}")
        
        print(f"\n推荐的主要触发轴: {analysis['recommendations']['primary_axis'].upper()}")
        print(f"推荐阈值: {analysis['recommendations']['primary_threshold']:.2f}")
        
    def generate_optimized_trigger_function(self):
        """
        生成优化的触发函数代码
        """
        if not self.analysis_results:
            print("请先调用 analyze_trigger_patterns() 进行分析")
            return None
            
        rec = self.analysis_results['recommendations']
        primary_axis = rec['primary_axis']
        threshold = rec['primary_threshold']
        
        # 生成新的_can_trigger函数代码
        function_code = f'''
def _can_trigger(self):
    """
    优化的触发检测函数
    基于{len(self.analysis_results['trigger_count'])}个用户动作样本分析生成
    主要检测轴: {primary_axis.upper()}
    """
    # 主要条件: {primary_axis}轴检测
    condition_primary = self.{primary_axis} < {threshold:.2f}
    
    # 时间间隔检查
    current_time = time.time()
    condition_time = (current_time - self.last_trigger_time) >= self.trigger_interval
    
    # 可选：添加组合条件提高准确性
    # condition_secondary = abs(self.accel_x) > 2.0 or abs(self.accel_z) > 2.0
    
    if condition_primary and condition_time:
        self.last_trigger_time = current_time
        return True
    
    return False
'''
        
        print("=== 生成的优化触发函数 ===")
        print(function_code)
        
        return function_code
    
    def save_data(self, filename=None):
        """
        保存收集的数据和分析结果
        """
        if filename is None:
            timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
            filename = f"imu_analysis_{timestamp}.json"
        
        data_to_save = {
            'collection_info': {
                'duration': self.collection_duration,
                'total_samples': len(self.imu_data_history),
                'trigger_samples': len(self.trigger_moments),
                'timestamp': datetime.now().isoformat()
            },
            'imu_data': self.imu_data_history,
            'trigger_moments': self.trigger_moments,
            'analysis_results': self.analysis_results
        }
        
        try:
            with open(filename, 'w', encoding='utf-8') as f:
                json.dump(data_to_save, f, indent=2, ensure_ascii=False)
            print(f"数据已保存到: {filename}")
        except Exception as e:
            print(f"保存数据时出错: {e}")
    
    def load_data(self, filename):
        """
        加载之前保存的数据
        """
        try:
            with open(filename, 'r', encoding='utf-8') as f:
                data = json.load(f)
            
            self.imu_data_history = data.get('imu_data', [])
            self.trigger_moments = data.get('trigger_moments', [])
            self.analysis_results = data.get('analysis_results', {})
            
            print(f"数据已从 {filename} 加载")
            print(f"包含 {len(self.imu_data_history)} 个IMU数据点，{len(self.trigger_moments)} 个触发点")
            
        except Exception as e:
            print(f"加载数据时出错: {e}")
    
    def plot_data(self):
        """
        绘制IMU数据和触发点的可视化图表
        """
        if not self.imu_data_history:
            print("没有数据可以绘制")
            return
            
        try:
            import matplotlib.pyplot as plt
            
            # 提取时间序列数据
            timestamps = [d['timestamp'] for d in self.imu_data_history]
            start_time = timestamps[0]
            time_series = [(t - start_time) for t in timestamps]
            
            accel_x_series = [d['accel_x'] for d in self.imu_data_history]
            accel_y_series = [d['accel_y'] for d in self.imu_data_history]
            accel_z_series = [d['accel_z'] for d in self.imu_data_history]
            
            # 触发点数据
            trigger_times = [(t['timestamp'] - start_time) for t in self.trigger_moments]
            trigger_x = [t['accel_x'] for t in self.trigger_moments]
            trigger_y = [t['accel_y'] for t in self.trigger_moments]
            trigger_z = [t['accel_z'] for t in self.trigger_moments]
            
            # 创建图表
            fig, (ax1, ax2, ax3) = plt.subplots(3, 1, figsize=(12, 10))
            
            # X轴加速度
            ax1.plot(time_series, accel_x_series, 'b-', alpha=0.7, label='Accel X')
            ax1.scatter(trigger_times, trigger_x, color='red', s=50, zorder=5, label='Triggers')
            ax1.set_ylabel('Accel X (m/s²)')
            ax1.legend()
            ax1.grid(True, alpha=0.3)
            
            # Y轴加速度
            ax2.plot(time_series, accel_y_series, 'g-', alpha=0.7, label='Accel Y')
            ax2.scatter(trigger_times, trigger_y, color='red', s=50, zorder=5, label='Triggers')
            ax2.set_ylabel('Accel Y (m/s²)')
            ax2.legend()
            ax2.grid(True, alpha=0.3)
            
            # Z轴加速度
            ax3.plot(time_series, accel_z_series, 'r-', alpha=0.7, label='Accel Z')
            ax3.scatter(trigger_times, trigger_z, color='red', s=50, zorder=5, label='Triggers')
            ax3.set_ylabel('Accel Z (m/s²)')
            ax3.set_xlabel('Time (seconds)')
            ax3.legend()
            ax3.grid(True, alpha=0.3)
            
            plt.title('IMU Data Analysis with Trigger Points')
            plt.tight_layout()
            plt.show()
            
        except ImportError:
            print("需要安装matplotlib来绘制图表: pip install matplotlib")
        except Exception as e:
            print(f"绘制图表时出错: {e}")
    
    def stop_collection(self):
        """停止数据收集"""
        self.collection_active = False
        print("数据收集已停止")


# 使用示例和测试函数
def example_usage():
    """使用示例"""
    print("=== IMU数据收集器使用示例 ===\n")
    
    # 创建收集器
    collector = ImuDataCollector()
    
    # 开始收集数据
    collector.start_collection(duration=10, description="测试手势收集")
    
    # 模拟用户在不同时间点标记触发动作


    for i in range(10):
        time.sleep(3)
        collector.mark_trigger("弹奏")
    

    
    # 等待收集完成
    time.sleep(5)
    
    # 分析数据
    analysis = collector.analyze_trigger_patterns()
    
    # 生成优化的触发函数
    optimized_function = collector.generate_optimized_trigger_function()
    
    # 保存数据
    collector.save_data()
    
    # 绘制图表（如果有matplotlib）
    collector.plot_data()


if __name__ == "__main__":
    example_usage()