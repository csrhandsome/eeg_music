import asyncio
import time
from bleak import BleakScanner, BleakClient

class Esp32BluetoothReader:
    def __init__(self):
        # 服务UUID
        self.NUS_SERVICE_UUID = "6E400001-B5A3-F393-E0A9-E50E24DCCA9E"
        # TX 特征的UUID，我们从此接收数据
        self.NUS_TX_CHAR_UUID = "6E400003-B5A3-F393-E0A9-E50E24DCCA9E"
        # RX 特征的UUID，我们向此发送数据 (此示例中未使用)
        # self.NUS_RX_CHAR_UUID = "6E400002-B5A3-F393-E0A9-E50E24DCCA9E"
        self.accel_x = 0
        self.accel_y = 0
        self.accel_z = 0
        self.trigger_count = 0 # 测试用
        self.is_triggered = False  # 外部接口：当前是否触发状态
        self.should_stop = False  # 停止标志，用于退出连接循环
        self.last_trigger_time = 0  # 上次触发时间
        self.trigger_interval = 0.15 # 触发间隔时间（秒） 这个比较重要，因为现在有出现一个问题，就是在example_combine_play.py中，在rate设置的时间内，会触发多次，因此需要这里来限制一下
        self.condition_time = None
        
    def start_detection(self,sender: int, data: bytearray):
        self.parse_data(sender, data)
        if self._can_trigger():
            self.is_triggered = True  # 更新触发状态
            self.trigger_count += 1
            print(f"触发次数: {self.trigger_count}")
        else:
        #     self.is_triggered = False  # 更新触发状态
            if self.accel_y < -5.0:
                print(f"不触发: x={self.accel_x}, y={self.accel_y}, z={self.accel_z} condition_time: {self.condition_time}")
        # print(f"x={self.accel_x}, y={self.accel_y}, z={self.accel_z}")      
        
    def _can_trigger(self):
        # 条件1: Y轴加速度必须小于-5 (动作检测)
        condition_y = self.accel_y < -5
        
        # 条件2: 时间间隔检查 - 确保两次触发间隔至少设定的间隔时间
        current_time = time.time()
        self.condition_time = (current_time - self.last_trigger_time) >= self.trigger_interval
        
        # 智能触发逻辑：
        # - 如果当前没有触发状态，检查所有条件
        # - 如果当前已经触发，不重复触发（保持锁存状态）
        if not self.is_triggered and condition_y and self.condition_time:
            # 更新上次触发时间
            self.last_trigger_time = current_time
            return True
        
        return False
    
    def parse_data(self, sender: int, data: bytearray):
        """
        解析收到的加速度计数据
        
        Args:
            sender: 发送者的句柄（在此不重要）。
            data: 收到的数据，是一个字节数组 (bytearray)。
        """
        text = data.decode('utf-8').strip()
        # ACC:-0.909,-3.611,-4.138
        if text.startswith('ACC:'):
            values = text[4:].split(',')
            if len(values) == 3:
                self.accel_x = float(values[0])
                self.accel_y = float(values[1])
                self.accel_z = float(values[2])
                # print(f"收到数据: x={self.accel_x}, y={self.accel_y}, z={self.accel_z}")
            
    async def connect(self):
        """
        主异步函数，负责扫描、连接和接收数据。
        """
        # 扫描并查找广播了Nordic UART服务的设备
        device = await BleakScanner.find_device_by_filter(
            lambda d, ad: self.NUS_SERVICE_UUID.lower() in ad.service_uuids
        )

        if device is None:
            print(f"错误:找不到广播了Nordic UART服务 ({self.NUS_SERVICE_UUID}) 的设备。")
            print("请确保您的设备已上电并正在广播。")
            return

        print(f"找到设备: {device.name} (地址: {device.address})")

        # 使用async with语句来管理连接，确保断开连接时资源被正确释放
        async with BleakClient(device) as client:# 离开的时候会自动调用清理的方法，会await蓝牙断开的操作
            if client.is_connected:
                print(f"成功连接到 {device.name}")
            else:
                print(f"连接失败 {device.name}")
                return

            # 订阅TX特征的通知，并将收到的数据交由 handle_rx_data 函数处理
            await client.start_notify(self.NUS_TX_CHAR_UUID, self.start_detection)
            # self.trigger()
            
            # 保持脚本运行以持续接收数据，直到收到停止信号
            while client.is_connected and not self.should_stop:
                await asyncio.sleep(1)
            
            print("ESP32连接正在断开...")
                
    def get_trigger_status(self):
        """
        外部接口：获取当前触发状态
        
        Returns:
            bool: True表示当前触发,False表示未触发
        """
        return self.is_triggered
    
    def reset_trigger_status(self):
        """
        外部接口：重置触发状态
        """
        self.is_triggered = False
    
    def stop_connection(self):
        """
        外部接口：停止蓝牙连接
        """
        print("收到停止信号,准备断开ESP32连接...")
        self.should_stop = True

    
    
if __name__ == "__main__":
    # 创建实例
    imureader = Esp32BluetoothReader()
    
    # 示例：使用外部接口
    print("触发状态:", imureader.get_trigger_status())  # 获取状态
    imureader.reset_trigger_status()  # 重置状态
    
    try:
        # 运行连接
        asyncio.run(imureader.connect())
    except KeyboardInterrupt:
        print("\n收到中断信号")
    finally:
        # 停止连接
        imureader.stop_connection()
        print("连接已停止")