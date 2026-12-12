"""IEC 104 主站演示：模拟调度主站。

先启动模拟器：python3 -m iec104.simulator
再运行本文件：python3 -m iec104.client
流程：STARTDT → 总召唤 → 遥控选择 → 遥控执行。
"""
import socket
import struct

from . import frames


class Master:
    def __init__(self, host="127.0.0.1", port=12404):
        self.sock = socket.create_connection((host, port), timeout=5)
        self.buf = b""
        self.n_s = 0
        self.n_r = 0

    def _send(self, frame: bytes):
        print("→", frame.hex(" ").upper())
        self.sock.sendall(frame)

    def _recv_frame(self) -> bytes:
        while len(self.buf) < 2 or len(self.buf) < self.buf[1] + 2:
            chunk = self.sock.recv(4096)
            if not chunk:
                raise ConnectionError("连接被关闭")
            self.buf += chunk
        frame_len = self.buf[1] + 2
        frame, self.buf = self.buf[:frame_len], self.buf[frame_len:]
        print("←", frame.hex(" ").upper())
        apdu = frames.parse_apdu(frame)
        if apdu["kind"] == "I":
            self.n_r = (apdu["n_s"] + 1) & 0x7FFF
        return frame

    def _send_i(self, asdu: bytes):
        self._send(frames.build_i_frame(self.n_s, self.n_r, asdu))
        self.n_s = (self.n_s + 1) & 0x7FFF

    def run(self):
        print("== STARTDT ==")
        self._send(frames.build_u_frame(frames.U_STARTDT_ACT))
        self._recv_frame()

        print("== 总召唤 ==")
        self._send_i(frames.build_asdu(
            frames.TYPE_INTERROGATION, frames.COT_ACTIVATION, 1,
            frames.obj_interrogation()))
        for _ in range(4):
            apdu = frames.parse_apdu(self._recv_frame())
            asdu = frames.parse_asdu(apdu["asdu"])
            if asdu["type"] == frames.TYPE_MEASURED_FLOAT:
                value = struct.unpack("<f", asdu["objects"][3:7])[0]
                print(f"   光伏功率 = {value:.1f} kW")
            elif asdu["type"] == frames.TYPE_SINGLE_POINT:
                print(f"   断路器 = {'合闸' if asdu['objects'][3] & 1 else '分闸'}")

        print("== 遥控选择（合闸）==")
        self._send_i(frames.build_asdu(
            frames.TYPE_SINGLE_COMMAND, frames.COT_ACTIVATION, 1,
            frames.obj_single_command(0x0005, on=True, select=True)))
        self._recv_frame()

        print("== 遥控执行 ==")
        self._send_i(frames.build_asdu(
            frames.TYPE_SINGLE_COMMAND, frames.COT_ACTIVATION, 1,
            frames.obj_single_command(0x0005, on=True, select=False)))
        self._recv_frame()
        print("完成")


if __name__ == "__main__":
    Master().run()
