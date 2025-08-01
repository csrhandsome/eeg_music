/*********************************************************************
 This is an example for our nRF52 based Bluefruit LE modules

 Pick one up today in the adafruit shop!

 Adafruit invests time and resources providing this open source code,
 please support Adafruit and open-source hardware by purchasing
 products from Adafruit!

 MIT license, check LICENSE for more information
 All text above, and the splash screen below must be included in
 any redistribution
*********************************************************************/
#include <bluefruit.h>
#include <Adafruit_LittleFS.h>
#include <InternalFileSystem.h>
#include "LSM6DS3.h" //IMU

// BLE Service
BLEDfu  bledfu;  // OTA DFU service
BLEDis  bledis;  // device information
BLEUart bleuart; // uart over ble
BLEBas  blebas;  // battery
LSM6DS3 myIMU(I2C_MODE, 0x6A);    //I2C device address 0x6A IMU
const float accelerationThreshold = 2.5; // Threshold for motion detection

// 位移计算相关变量
float velocityX = 0, velocityY = 0, velocityZ = 0;
float displacementX = 0, displacementY = 0, displacementZ = 0;
unsigned long lastTime = 0;
const float gravity = 9.8; // 重力加速度
unsigned long lastResetTime = 0;
const unsigned long resetInterval = 30000; // 30秒重置一次，防止累积误差

// 记录大加速度的变量
float bigger_accelX = 0, bigger_accelY = 0, bigger_accelZ = 0;


// 重置位移和速度的函数
void resetDisplacement() {
  velocityX = velocityY = velocityZ = 0;
  displacementX = displacementY = displacementZ = 0;
  // Serial.println("位移数据已重置");
}

void record_bigger_acc(float accelX, float accelY, float accelZ)
{
  if (abs(accelX) > abs(bigger_accelX)) {
    bigger_accelX = accelX;
    Serial.println("X: " + String(bigger_accelX));
  }
  if (abs(accelY) > abs(bigger_accelY)) {
    bigger_accelY = accelY;
    Serial.println("Y: " + String(bigger_accelY));
  }
  if (abs(accelZ) > abs(bigger_accelZ)) {
    bigger_accelZ = accelZ;
    Serial.println("Z: " + String(bigger_accelZ));
  }
}

void setup()
{
  Serial.begin(115200);
  
  // 初始化IMU 必不可少的，和实例代码里面一样
  if (myIMU.begin() != 0) {
    Serial.println("Device error");
  } else {
    Serial.println("Device OK!");   
  }
  
#if CFG_DEBUG
  // Blocking wait for connection when debug mode is enabled via IDE
  while ( !Serial ) yield();
#endif
  
  Serial.println("Bluefruit52 BLEUART Example");
  Serial.println("---------------------------\n");

  // Setup the BLE LED to be enabled on CONNECT
  // Note: This is actually the default behavior, but provided
  // here in case you want to control this LED manually via PIN 19
  Bluefruit.autoConnLed(true);

  // Config the peripheral connection with maximum bandwidth 
  // more SRAM required by SoftDevice
  // Note: All config***() function must be called before begin()
  Bluefruit.configPrphBandwidth(BANDWIDTH_MAX);

  Bluefruit.begin();
  Bluefruit.setTxPower(4);    // Check bluefruit.h for supported values
  //Bluefruit.setName(getMcuUniqueID()); // useful testing with multiple central connections
  Bluefruit.Periph.setConnectCallback(connect_callback);
  Bluefruit.Periph.setDisconnectCallback(disconnect_callback);

  // To be consistent OTA DFU should be added first if it exists
  bledfu.begin();

  // Configure and Start Device Information Service
  bledis.setManufacturer("Adafruit Industries");
  bledis.setModel("Bluefruit Feather52");
  bledis.begin();

  // Configure and Start BLE Uart Service
  bleuart.begin();

  // Start BLE Battery Service
  blebas.begin();
  blebas.write(100);

  // Set up and start advertising
  startAdv();

  // 初始化时间
  lastTime = millis();
  lastResetTime = millis();

  Serial.println("Please use Adafruit's Bluefruit LE app to connect in UART mode");
  Serial.println("Once connected, enter character(s) that you wish to send");
}

void startAdv(void)
{
  // Advertising packet
  Bluefruit.Advertising.addFlags(BLE_GAP_ADV_FLAGS_LE_ONLY_GENERAL_DISC_MODE);
  Bluefruit.Advertising.addTxPower();

  // Include bleuart 128-bit uuid
  Bluefruit.Advertising.addService(bleuart);

  // Secondary Scan Response packet (optional)
  // Since there is no room for 'Name' in Advertising packet
  Bluefruit.ScanResponse.addName();
  
  /* Start Advertising
   * - Enable auto advertising if disconnected
   * - Interval:  fast mode = 20 ms, slow mode = 152.5 ms
   * - Timeout for fast mode is 30 seconds
   * - Start(timeout) with timeout = 0 will advertise forever (until connected)
   * 
   * For recommended advertising interval
   * https://developer.apple.com/library/content/qa/qa1931/_index.html   
   */
  Bluefruit.Advertising.restartOnDisconnect(true);
  Bluefruit.Advertising.setInterval(32, 244);    // in unit of 0.625 ms
  Bluefruit.Advertising.setFastTimeout(30);      // number of seconds in fast mode
  Bluefruit.Advertising.start(0);                // 0 = Don't stop advertising after n seconds  
}

void loop()
{
  // Forward data from HW Serial to BLEUART
  // Delay to wait for enough input, since we have a limited transmission buffer
  delay(2);

  //Accelerometer 以g为单位
  float aX = myIMU.readFloatAccelX();
  float aY = myIMU.readFloatAccelY();
  float aZ = myIMU.readFloatAccelZ();

  // 计算位移
  unsigned long currentTime = millis();
  float deltaTime = (currentTime - lastTime) / 1000.0; // 转换为秒
  
  if (deltaTime > 0) {
    // 重力补偿（假设Z轴向上）
    float accelX = aX * gravity; // 转换为m/s²
    float accelY = aY * gravity;
    float accelZ = (aZ - 1.0) * gravity; // 减去1g重力
    
    // 只有当加速度超过阈值时才计算位移（减少噪声）
    // if (abs(accelX) > accelerationThreshold || abs(accelY) > accelerationThreshold || abs(accelZ) > accelerationThreshold) {
    //   // 计算速度 (v = v0 + a*t)
    //   velocityX += accelX * deltaTime;
    //   velocityY += accelY * deltaTime;
    //   velocityZ += accelZ * deltaTime;
      
    //   // 计算位移 (s = s0 + v*t + 0.5*a*t²)
    //   displacementX += velocityX * deltaTime + 0.5 * accelX * deltaTime * deltaTime;
    //   displacementY += velocityY * deltaTime + 0.5 * accelY * deltaTime * deltaTime;
    //   displacementZ += velocityZ * deltaTime + 0.5 * accelZ * deltaTime * deltaTime;
    // } else {
    //   // 低于阈值时逐渐减速（模拟摩擦力）
    //   velocityX *= 0.95;
    //   velocityY *= 0.95;
    //   velocityZ *= 0.95;
    // }
    
    lastTime = currentTime;
    
    // 初始化缓冲区数据，格式为：ACC:加速度X,加速度Y,加速度Z
    char buffer[128];
    sprintf(buffer, "ACC:%.3f,%.3f,%.3f\n", 
            accelX, accelY, accelZ);
    record_bigger_acc(accelX,accelY,accelZ);
    // 往BLEUART写数据
    bleuart.write(buffer, strlen(buffer));
    
    delay(50);
    // 定期重置位移数据，防止累积误差
    if (currentTime - lastResetTime > resetInterval) {
      // resetDisplacement();
      bigger_accelX = 0;
      bigger_accelY = 0;
      bigger_accelZ = 0;
      lastResetTime = currentTime;
    }

  }

  // //Gyroscope
  // Serial.print("\nGyroscope:\n");
  // Serial.print(" X1 = ");
  // Serial.println(myIMU.readFloatGyroX(), 4);
  // Serial.print(" Y1 = ");
  // Serial.println(myIMU.readFloatGyroY(), 4);
  // Serial.print(" Z1 = ");
  // Serial.println(myIMU.readFloatGyroZ(), 4);

  // //Thermometer
  // Serial.print("\nThermometer:\n");
  // Serial.print(" Degrees C1 = ");
  // Serial.println(myIMU.readTempC(), 4);
  // Serial.print(" Degrees F1 = ");
  // Serial.println(myIMU.readTempF(), 4);

  // Forward from BLEUART to HW Serial and process commands
  static String command = "";
  while ( bleuart.available() )
  {
    uint8_t ch;
    ch = (uint8_t) bleuart.read();
    Serial.write(ch);
    
    // 处理命令
    if (ch == '\n' || ch == '\r') {
      command.trim();
      if (command.equalsIgnoreCase("RESET")) {
        resetDisplacement();
        bleuart.write("RESET_OK\n", 9);
      }
      command = "";
    } else {
      command += (char)ch;
    }
  }

}
// callback invoked when central connects
void connect_callback(uint16_t conn_handle)
{
  // Get the reference to current connection
  BLEConnection* connection = Bluefruit.Connection(conn_handle);

  char central_name[32] = { 0 };
  connection->getPeerName(central_name, sizeof(central_name));

  Serial.print("Connected to ");
  Serial.println(central_name);
}

/**
 * Callback invoked when a connection is dropped
 * @param conn_handle connection where this event happens
 * @param reason is a BLE_HCI_STATUS_CODE which can be found in ble_hci.h
 */
void disconnect_callback(uint16_t conn_handle, uint8_t reason)
{
  (void) conn_handle;
  (void) reason;

  Serial.println();
  Serial.print("Disconnected, reason = 0x"); Serial.println(reason, HEX);
}
