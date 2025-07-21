import asyncio
from bleak import BleakScanner, BleakClient

class Esp32BluetoothReader:
    def __init__(self):
        # 服务UUID
        self.NUS_SERVICE_UUID = "6E400001-B5A3-F393-E0A9-E50E24DCCA9E"
        # TX 特征的UUID，我们从此接收数据
        self.NUS_TX_CHAR_UUID = "6E400003-B5A3-F393-E0A9-E50E24DCCA9E"
        # RX 特征的UUID，我们向此发送数据 (此示例中未使用)
        # self.NUS_RX_CHAR_UUID = "6E400002-B5A3-F393-E0A9-E50E24DCCA9E"


    def handle_rx_data(self,sender: int, data: bytearray):
        """
        这是一个回调函数，每当收到数据时就会被调用。
        
        Args:
            sender: 发送者的句柄（在此不重要）。
            data: 收到的数据，是一个字节数组 (bytearray)。
        """
        # 将字节数组解码为UTF-8字符串并打印
        # 如果您发送的是二进制数据，请直接处理 `data` 字节数组
        try:
            text = data.decode('utf-8')
            print(f"收到数据: {text}", end='', flush=True)
        except UnicodeDecodeError:
            print(f"收到二进制数据: {data.hex()}")
            
    async def connect(self):
        """
        主异步函数，负责扫描、连接和接收数据。
        """
        print("正在扫描BLE设备...")
        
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
        async with BleakClient(device) as client:
            if client.is_connected:
                print(f"成功连接到 {device.name}")
            else:
                print(f"连接失败 {device.name}")
                return

            print("正在订阅通知...")
            # 订阅TX特征的通知，并将收到的数据交由 handle_rx_data 函数处理
            await client.start_notify(self.NUS_TX_CHAR_UUID, self.handle_rx_data)
            print("订阅成功！现在可以从设备接收数据了。按 Ctrl+C 退出。")
            
            # 保持脚本运行以持续接收数据
            while client.is_connected:
                await asyncio.sleep(1)
                
if __name__ == "__main__":
    try:
        # 运行主异步函数
        asyncio.run(Esp32BluetoothReader().connect())
    except KeyboardInterrupt:
        print("\n程序已退出。")