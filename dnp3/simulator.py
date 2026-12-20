"""模拟一台 DNP3 子站（RTU）+ 主站轮询/遥控演示。

真实场景里主站经串口或 TCP 20000 连子站，周期类轮询取数、
事件靠 Class 1/2/3 或非请求应答上报，遥控走选控（SBO）两步。
这里不开端口，直接用函数喂完整链路帧、收应答帧。
运行：python3 -m dnp3.simulator
"""
from .frames import (CROB_CLOSE, CROB_LATCH_OFF, CROB_TRIP, Crob,
                     FC_DIRECT_OPERATE, FC_OPERATE, FC_READ, FC_SELECT,
                     FC_WRITE, IIN1_CLASS1_EVENTS, IIN1_DEVICE_RESTART,
                     build_app_response, build_crob_request, class_poll,
                     crob_object, encode_analog_g30v1, encode_binary_flag,
                     object_header_range, parse_objects, read_points,
                     unwrap_frame, wrap_frame)

MASTER_ADDR = 1
OUTSTATION_ADDR = 10


class Outstation:
    """一台 RTU：数字输入/模拟输入/数字输出点表 + 事件队列 + 选控状态。"""

    def __init__(self, address=OUTSTATION_ADDR, master=MASTER_ADDR):
        self.address = address
        self.master = master
        self.binary_inputs = [True, False, True, False]   # 断路器/刀闸位置等
        self.analog_inputs = [11050, 523, -120]           # 电压/电流/功率（工程量整数）
        self.binary_outputs = [False, False]              # 遥控出口
        self.events = {1: [], 2: [], 3: []}              # 类 -> [(索引, 状态)]
        self.iin1 = IIN1_DEVICE_RESTART                   # 上电置重启位，主站写 g80v1 清除
        self._selected = None                             # (索引, CROB 编码) 选控暂存
        self._transport_seq = 0

    def set_binary_input(self, index: int, state: bool, cls: int = 1):
        """变位产生事件，进对应类队列（断路器变位通常 Class 1）。"""
        if self.binary_inputs[index] != state:
            self.binary_inputs[index] = state
            self.events[cls].append((index, state))

    def _iin(self):
        iin1 = self.iin1
        if self.events[1]:
            iin1 |= IIN1_CLASS1_EVENTS
        if self.events[2]:
            iin1 |= 0x04
        if self.events[3]:
            iin1 |= 0x08
        return (iin1, 0)

    def handle(self, frame: bytes):
        """处理一帧主站请求，返回应答帧；不是发给我的返回 None。"""
        link, app = unwrap_frame(frame)
        if link.dest != self.address:
            return None
        if app.function == FC_READ:
            objects = self._read_objects(app.objects)
            return self._respond(objects, app.seq)
        if app.function in (FC_SELECT, FC_OPERATE, FC_DIRECT_OPERATE):
            return self._respond(self._control(app), app.seq)
        if app.function == FC_WRITE:
            for block in parse_objects(app.objects, with_data=True):
                if (block.group, block.variation) == (80, 1):
                    # 写 g80v1：清掉写 0 的 IIN 位（典型清重启位）
                    for _idx, raw in block.points:
                        self.iin1 &= raw[0]
            return self._respond(b"", app.seq)
        return self._respond(b"", app.seq, iin=(self.iin1, 0x01))

    def _respond(self, objects: bytes, seq: int, iin=None) -> bytes:
        app = build_app_response(objects, seq=seq,
                                 iin=iin or self._iin())
        frame = wrap_frame(self.master, self.address, app,
                           from_master=False,
                           transport_seq=self._transport_seq)
        self._transport_seq = (self._transport_seq + 1) & 0x3F
        return frame

    def _read_objects(self, request_objects: bytes) -> bytes:
        out = bytearray()
        for block in parse_objects(request_objects, with_data=False):
            if block.group == 60:                    # 类轮询
                out += self._class_data(block.variation - 1)
            elif (block.group, block.variation) == (30, 1):
                out += object_header_range(30, 1, block.start, block.stop)
                for i in range(block.start, block.stop + 1):
                    out += encode_analog_g30v1(self.analog_inputs[i])
            elif (block.group, block.variation) == (1, 2):
                out += object_header_range(1, 2, block.start, block.stop)
                for i in range(block.start, block.stop + 1):
                    out += bytes([encode_binary_flag(
                        self.binary_inputs[i])])
            # 其它对象本模拟器不返回（真实子站会在 IIN2 置 OBJECT_UNKNOWN）
        return bytes(out)

    def _class_data(self, cls: int) -> bytes:
        if cls == 0:      # 静态数据全量：数字输入 + 模拟输入 + 数字输出
            out = bytearray()
            out += object_header_range(1, 2, 0, len(self.binary_inputs) - 1)
            out += bytes(encode_binary_flag(s) for s in self.binary_inputs)
            out += object_header_range(30, 1, 0, len(self.analog_inputs) - 1)
            for value in self.analog_inputs:
                out += encode_analog_g30v1(value)
            out += object_header_range(10, 2, 0,
                                       len(self.binary_outputs) - 1)
            out += bytes(encode_binary_flag(s)
                         for s in self.binary_outputs)
            return bytes(out)
        # 事件类：g2v1（索引前缀 + 标志字节），读走即清队列
        events, self.events[cls] = self.events[cls], []
        if not events:
            return b""
        out = bytearray([2, 1, 0x17, len(events)])
        for index, state in events:
            out += bytes([index, encode_binary_flag(state)])
        return bytes(out)

    def _control(self, app) -> bytes:
        block = parse_objects(app.objects, with_data=True)[0]
        index, raw = block.points[0]
        crob = Crob.decode(raw)
        status = 0
        if app.function == FC_SELECT:
            self._selected = (index, raw)            # 只暂存，不动作
        elif app.function == FC_OPERATE:
            if self._selected != (index, raw):       # 没选或选后改了参数
                status = 2                           # NO_SELECT
            else:
                self._apply(index, crob)
            self._selected = None
        else:                                        # DIRECT_OPERATE
            self._apply(index, crob)
        reply = Crob(crob.control_code, crob.count, crob.on_time_ms,
                     crob.off_time_ms, status=status)
        return crob_object(index, reply)

    def _apply(self, index: int, crob: Crob):
        code = crob.control_code
        if code in (CROB_CLOSE,) or code & 0x0F == 3:      # 合闸/锁存开
            self.binary_outputs[index] = True
        elif code in (CROB_TRIP, CROB_LATCH_OFF) or code & 0x0F in (2, 4):
            self.binary_outputs[index] = False
        elif code & 0x0F == 1:                             # 脉冲开（简化：置位）
            self.binary_outputs[index] = True


def master_frame(app: bytes, seq: int = 0) -> bytes:
    """主站组帧：目的=子站，源=主站，控制 0xC4。"""
    return wrap_frame(OUTSTATION_ADDR, MASTER_ADDR, app,
                      from_master=True, transport_seq=seq)


def demo():
    rtu = Outstation()
    print(f"模拟 DNP3：主站地址 {MASTER_ADDR}，子站（RTU）地址 "
          f"{OUTSTATION_ADDR}\n")

    def exchange(label, app, seq=0):
        request = master_frame(app, seq)
        response = rtu.handle(request)
        print(f"[{label}]")
        print("请求:", request.hex(" ").upper())
        print("应答:", response.hex(" ").upper())
        _link, msg = unwrap_frame(response)
        print(f"  -> {msg.function_name} seq={msg.seq} "
              f"IIN={msg.iin[0]:02X} {msg.iin[1]:02X}")
        for block in parse_objects(msg.objects, with_data=True):
            points = ", ".join(f"[{i}]={raw.hex(' ').upper()}"
                               for i, raw in block.points)
            print(f"     {block.name} g{block.group}v{block.variation}: "
                  f"{points}")
        print()
        return msg

    # 1. 完整性轮询：Class 0 静态 + Class 1/2/3 事件
    exchange("完整性轮询 Class 0-3", class_poll((0, 1, 2, 3), seq=1), 1)
    # 2. 断路器变位 -> Class 1 事件轮询取走
    rtu.set_binary_input(1, True, cls=1)
    exchange("Class 1 事件轮询", class_poll((1,), seq=2), 2)
    # 3. 按范围读模拟输入
    exchange("读模拟输入 g30v1[0..2]", read_points(30, 1, 0, 2, seq=3), 3)
    # 4. 选控合闸：SELECT 暂存 -> OPERATE 执行（出口 0）
    exchange("选控 SELECT 合闸", build_crob_request(
        FC_SELECT, 0, CROB_CLOSE, seq=4), 4)
    print(f"  SELECT 后出口状态: {rtu.binary_outputs}（不应动作）")
    exchange("选控 OPERATE 合闸", build_crob_request(
        FC_OPERATE, 0, CROB_CLOSE, seq=5), 5)
    print(f"  OPERATE 后出口状态: {rtu.binary_outputs}\n")
    # 5. 直接操作跳闸（出口 0）
    exchange("直接操作 DIRECT_OPERATE 跳闸", build_crob_request(
        FC_DIRECT_OPERATE, 0, CROB_TRIP, seq=6), 6)
    print(f"  跳闸后出口状态: {rtu.binary_outputs}")


if __name__ == "__main__":
    demo()
