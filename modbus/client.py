"""Modbus TCP 主站客户端演示：连模拟器读逆变器数据、下发限功率。

先启动模拟器：python3 -m modbus.simulator
再运行本文件：python3 -m modbus.client
"""
import socket

from . import frames


class ModbusTcpClient:
    def __init__(self, host="127.0.0.1", port=1502, unit=1):
        self.sock = socket.create_connection((host, port), timeout=5)
        self.unit = unit
        self.tid = 0

    def _request(self, pdu: bytes) -> bytes:
        self.tid += 1
        self.sock.sendall(frames.build_tcp_frame(self.tid, self.unit, pdu))
        header = self._recv_exact(7)
        length = int.from_bytes(header[4:6], "big")
        body = self._recv_exact(length - 1)
        _, _, response_pdu = frames.parse_tcp_frame(header + body)
        return response_pdu

    def _recv_exact(self, n: int) -> bytes:
        data = b""
        while len(data) < n:
            chunk = self.sock.recv(n - len(data))
            if not chunk:
                raise ConnectionError("连接被关闭")
            data += chunk
        return data

    def read_holding(self, address: int, quantity: int):
        pdu = frames.pdu_read_registers(frames.FC_READ_HOLDING, address, quantity)
        return frames.parse_read_response(self._request(pdu))

    def write_single(self, address: int, value: int):
        response = self._request(frames.pdu_write_single(address, value))
        if response[0] & 0x80:
            raise RuntimeError(f"写入异常，异常码 0x{response[1]:02X}")


if __name__ == "__main__":
    client = ModbusTcpClient()
    regs = client.read_holding(0, 6)
    print(f"直流电压 {regs[0] / 10:.1f} V")
    print(f"直流电流 {regs[1] / 100:.2f} A")
    print(f"交流功率 {regs[2] / 10:.1f} kW")
    print(f"今日发电量 {regs[3] / 10:.1f} kWh")
    print(f"运行状态 {regs[4]}（1=运行）")
    print(f"功率限值 {regs[5]}%")
    client.write_single(5, 80)
    print("已下发限功率 80%，回读确认：", client.read_holding(5, 1)[0], "%")
