"""IEC 104 子站模拟器：模拟一座光伏电站远动子站。

点表约定：
  遥信 0x0001  断路器状态（1=合闸）
  遥测 0x4001  光伏功率 kW（短浮点）
  遥控 0x0005  并网开关（选择-执行两步）

行为：STARTDT 确认 → 总召唤全量上送 → 遥控选择/执行确认。
序号：本机发送序号递增，接收序号确认对方帧。

运行：python3 -m iec104.simulator [端口，默认 12404]
（标准端口 2404 需特权，学习用 12404）
"""
import socket
import struct
import sys
import threading

from . import frames

COMMON_ADDR = 1
IOA_BREAKER = 0x0001
IOA_POWER = 0x4001
IOA_SWITCH = 0x0005


class Station:
    def __init__(self):
        self.breaker_on = True
        self.power_kw = 95.0
        self.n_s = 0          # 本机发送序号
        self.n_r = 0          # 期望对方下一帧序号
        self.started = False
        self.selected = None  # 已选择待执行的遥控

    def _i(self, asdu: bytes) -> bytes:
        frame = frames.build_i_frame(self.n_s, self.n_r, asdu)
        self.n_s = (self.n_s + 1) & 0x7FFF
        return frame

    def handle(self, frame: bytes):
        """处理一帧，返回应答帧列表。"""
        apdu = frames.parse_apdu(frame)
        if apdu["kind"] == "U":
            if apdu["function"] == frames.U_STARTDT_ACT:
                self.started = True
                return [frames.build_u_frame(frames.U_STARTDT_CON)]
            if apdu["function"] == frames.U_TESTFR_ACT:
                return [frames.build_u_frame(frames.U_TESTFR_CON)]
            if apdu["function"] == frames.U_STOPDT_ACT:
                self.started = False
                return [frames.build_u_frame(frames.U_STOPDT_CON)]
            return []
        if apdu["kind"] == "S":
            return []
        # I 帧
        self.n_r = (apdu["n_s"] + 1) & 0x7FFF
        asdu = frames.parse_asdu(apdu["asdu"])
        if asdu["type"] == frames.TYPE_INTERROGATION:
            return self._interrogation()
        if asdu["type"] == frames.TYPE_SINGLE_COMMAND:
            return self._command(asdu)
        return [frames.build_s_frame(self.n_r)]

    def _interrogation(self):
        """总召唤：确认 → 遥信全量 → 遥测全量 → 结束。"""
        replies = []
        replies.append(self._i(frames.build_asdu(
            frames.TYPE_INTERROGATION, frames.COT_ACTIVATION_CON,
            COMMON_ADDR, frames.obj_interrogation())))
        replies.append(self._i(frames.build_asdu(
            frames.TYPE_SINGLE_POINT, frames.COT_INTERROGATED, COMMON_ADDR,
            frames.obj_single_point(IOA_BREAKER, 1 if self.breaker_on else 0))))
        replies.append(self._i(frames.build_asdu(
            frames.TYPE_MEASURED_FLOAT, frames.COT_INTERROGATED, COMMON_ADDR,
            frames.obj_measured_float(IOA_POWER, self.power_kw))))
        replies.append(self._i(frames.build_asdu(
            frames.TYPE_INTERROGATION, frames.COT_ACTIVATION_TERM,
            COMMON_ADDR, frames.obj_interrogation())))
        return replies

    def _command(self, asdu):
        objects = asdu["objects"]
        ioa = int.from_bytes(objects[0:3], "little")
        sco = objects[3]
        select = bool(sco & 0x80)
        on = bool(sco & 0x01)
        if select:
            self.selected = (ioa, on)
        else:
            if self.selected == (ioa, on) and ioa == IOA_SWITCH:
                self.breaker_on = on
            self.selected = None
        confirm = frames.build_asdu(
            frames.TYPE_SINGLE_COMMAND, frames.COT_ACTIVATION_CON,
            COMMON_ADDR, frames.obj_single_command(ioa, on, select))
        return [self._i(confirm)]


def serve(port: int = 12404):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as server:
        server.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        server.bind(("127.0.0.1", port))
        server.listen(5)
        print(f"104 子站模拟器监听 127.0.0.1:{port}，Ctrl+C 退出")
        while True:
            conn, _ = server.accept()
            threading.Thread(target=_handle_conn, args=(conn,), daemon=True).start()


def _handle_conn(conn):
    station = Station()
    with conn:
        buf = b""
        while True:
            chunk = conn.recv(4096)
            if not chunk:
                return
            buf += chunk
            while len(buf) >= 2:
                if buf[0] != frames.START:
                    buf = buf[1:]  # 重新同步：丢字节找 0x68
                    continue
                frame_len = buf[1] + 2
                if len(buf) < frame_len:
                    break
                frame, buf = buf[:frame_len], buf[frame_len:]
                for reply in station.handle(frame):
                    conn.sendall(reply)


if __name__ == "__main__":
    serve(int(sys.argv[1]) if len(sys.argv) > 1 else 12404)
