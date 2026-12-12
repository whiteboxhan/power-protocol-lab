"""Modbus TCP 从站模拟器：模拟一台光伏逆变器。

寄存器映射（保持寄存器，地址从 0 起）：
  0  直流电压  单位 0.1V    例：7500 = 750.0V
  1  直流电流  单位 0.01A
  2  交流功率  单位 0.1kW
  3  今日发电量 单位 0.1kWh
  4  运行状态  0=停机 1=运行 2=故障
  5  功率限值百分比（可写，EMS 下发限功率时用）

运行：python3 -m modbus.simulator [端口，默认 1502]
"""
import socket
import struct
import sys
import threading

from . import frames


class InverterSlave:
    def __init__(self):
        self.holding = [7500, 1250, 950, 4321, 1, 100] + [0] * 10
        self.input_regs = [0] * 16

    def handle_pdu(self, pdu: bytes) -> bytes:
        function = pdu[0]
        try:
            if function in (frames.FC_READ_HOLDING, frames.FC_READ_INPUT):
                address, quantity = struct.unpack(">HH", pdu[1:5])
                bank = self.holding if function == frames.FC_READ_HOLDING else self.input_regs
                if address + quantity > len(bank):
                    return frames.pdu_exception(function, frames.EX_ILLEGAL_ADDRESS)
                data = b"".join(struct.pack(">H", v) for v in bank[address:address + quantity])
                return bytes([function, len(data)]) + data
            if function == frames.FC_WRITE_SINGLE:
                address, value = struct.unpack(">HH", pdu[1:5])
                if address >= len(self.holding):
                    return frames.pdu_exception(function, frames.EX_ILLEGAL_ADDRESS)
                self.holding[address] = value
                return pdu  # 正常应答 = 原样回显
            if function == frames.FC_WRITE_MULTIPLE:
                address, quantity = struct.unpack(">HH", pdu[1:5])
                if address + quantity > len(self.holding):
                    return frames.pdu_exception(function, frames.EX_ILLEGAL_ADDRESS)
                values = struct.unpack(f">{quantity}H", pdu[6:6 + quantity * 2])
                self.holding[address:address + quantity] = values
                return struct.pack(">BHH", function, address, quantity)
            return frames.pdu_exception(function, frames.EX_ILLEGAL_FUNCTION)
        except (struct.error, IndexError):
            return frames.pdu_exception(function, frames.EX_ILLEGAL_VALUE)


def serve(port: int = 1502):
    slave = InverterSlave()
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("127.0.0.1", port))
        server.listen(5)
        print(f"逆变器模拟器监听 127.0.0.1:{port}，Ctrl+C 退出")
        while True:
            conn, _ = server.accept()
            threading.Thread(target=_handle_conn, args=(conn, slave), daemon=True).start()


def _handle_conn(conn, slave):
    with conn:
        buf = b""
        while True:
            chunk = conn.recv(1024)
            if not chunk:
                return
            buf += chunk
            while len(buf) >= 7:
                length = struct.unpack(">H", buf[4:6])[0]
                frame_len = 6 + length
                if len(buf) < frame_len:
                    break
                frame, buf = buf[:frame_len], buf[frame_len:]
                tid, unit, pdu = frames.parse_tcp_frame(frame)
                response = slave.handle_pdu(pdu)
                conn.sendall(frames.build_tcp_frame(tid, unit, response))


if __name__ == "__main__":
    serve(int(sys.argv[1]) if len(sys.argv) > 1 else 1502)
