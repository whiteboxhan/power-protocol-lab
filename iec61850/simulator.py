"""GOOSE 发布/订阅模拟：保护跳闸场景。

发布者（保护 IED）：状态变化时 stNum+1、sqNum 清零，然后按
2ms→4ms→8ms→…→心跳间隔的节奏重发（学习版只演示序号逻辑）。
订阅者（断路器智能终端）：stNum 变化=新事件执行；
sqNum 递增=重发忽略；超时未收到=链路告警。

运行：python3 -m iec61850.simulator
"""
from . import goose

SRC_MAC = bytes.fromhex("001B213A4C5D")


class Publisher:
    def __init__(self):
        self.trip = False
        self.st_num = 1
        self.sq_num = 0

    def frame(self) -> bytes:
        return goose.build_goose_frame(
            SRC_MAC, appid=0x0001,
            gocb_ref="PROT_IED/LD0/LLN0$GO$gcbTrip",
            dat_set="PROT_IED/LD0/LLN0$dsGOOSE1",
            go_id="TripGOOSE",
            st_num=self.st_num, sq_num=self.sq_num,
            values=[self.trip])

    def set_trip(self, value: bool):
        if value != self.trip:
            self.trip = value
            self.st_num += 1
            self.sq_num = 0
        return self.frame()

    def retransmit(self):
        self.sq_num += 1
        return self.frame()


class Subscriber:
    def __init__(self):
        self.last_st = None
        self.breaker_tripped = False

    def receive(self, frame: bytes) -> str:
        msg = goose.parse_goose_frame(frame)
        if msg["st_num"] != self.last_st:
            self.last_st = msg["st_num"]
            if msg["values"] and msg["values"][0]:
                self.breaker_tripped = True
                return f"新事件 stNum={msg['st_num']}：收到跳闸，断路器分闸！"
            return f"新事件 stNum={msg['st_num']}：跳闸信号复归"
        return f"重发帧 sqNum={msg['sq_num']}：忽略（已处理过）"


if __name__ == "__main__":
    pub, sub = Publisher(), Subscriber()
    print("== 心跳阶段（无事件，周期重发）==")
    for _ in range(2):
        frame = pub.retransmit()
        print(frame[:26].hex(" ").upper(), "…")
        print(" ", sub.receive(frame))
    print("== 故障发生，保护动作 ==")
    frame = pub.set_trip(True)
    print(frame.hex(" ").upper())
    print(" ", sub.receive(frame))
    print("== 连发保可靠（丢一帧也不怕）==")
    for _ in range(3):
        print(" ", sub.receive(pub.retransmit()))
    print("断路器已分闸：", sub.breaker_tripped)
