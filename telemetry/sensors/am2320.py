from smbus2 import SMBus
import time

class AM2320:
    def __init__(self, bus_number=1, address=0x5C):
        """Initialize the AM2320 sensor.
        
        Args:
            bus_number (int): I2C bus number (default: 1)
            address (int): I2C address of the sensor (default: 0x5C)
        """
        self.bus = SMBus(bus_number)
        self.address = address
    
    def wake_up(self):
        """Wake up the sensor by sending a command."""
        try:
            self.bus.write_byte(self.address, 0x00)
        except:
            pass
        time.sleep(0.1)
    
    @staticmethod
    def _check_frame(data):
        """Raise ValueError unless data is an intact reply to the read command."""
        if len(data) != 8 or data[0] != 0x03 or data[1] != 0x04:
            raise ValueError(f"unexpected reply: {bytes(data).hex(' ')}")
        
        # CRC-16/Modbus over the first six bytes, sent low byte first
        crc = 0xFFFF
        for byte in data[:6]:
            crc ^= byte
            for _ in range(8):
                crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
        if crc != (data[7] << 8 | data[6]):
            raise ValueError(f"checksum mismatch: {bytes(data).hex(' ')}")
    
    def read_data(self):
        """Read temperature and humidity data from the sensor.
        
        Returns:
            tuple: (temperature, humidity) or (None, None) if reading fails
        """
        try:
            # Wake up the sensor
            self.wake_up()
            
            # Send read command
            self.bus.write_i2c_block_data(self.address, 0x03, [0x00, 0x04])
            time.sleep(0.05)
            
            # Read data
            data = self.bus.read_i2c_block_data(self.address, 0x00, 8)
            
            self._check_frame(data)
            
            # Calculate temperature and humidity
            humidity = (data[2] << 8 | data[3]) / 10.0
            # Bit 15 is the sign, the other bits are the size (not two's complement)
            temperature = ((data[4] & 0x7F) << 8 | data[5]) / 10.0
            if data[4] & 0x80:
                temperature = -temperature
            
            return temperature, humidity
        except Exception as e:
            print(f"Error reading from AM2320: {e}")
            return None, None
    
    def get_temperature(self):
        """Get only the temperature reading.
        
        Returns:
            float: Temperature in Celsius or None if reading fails
        """
        temperature, _ = self.read_data()
        return temperature
    
    def get_humidity(self):
        """Get only the humidity reading.
        
        Returns:
            float: Humidity percentage or None if reading fails
        """
        _, humidity = self.read_data()
        return humidity


# Example usage
if __name__ == "__main__":
    sensor = AM2320()
    temperature, humidity = sensor.read_data()
    
    if temperature is not None and humidity is not None:
        print(f"Temperature: {temperature}°C")
        print(f"Humidity: {humidity}%")
    else:
        print("Failed to read sensor data")