# MQTT 图解

## 发布订阅模型

```
 储能网关 ──PUBLISH ess/site1/bms/telemetry──┐
 光伏逆变器 ─PUBLISH pv/site1/inverter/data──┤
                                             ▼
                                        ┌─────────┐
                                        │ Broker  │  按主题路由
                                        └─────────┘
                                             │
              ┌──────────────┬───────────────┼──────────────┐
              ▼              ▼               ▼              ▼
          云监控平台      运维 App       数据落库服务    告警服务
        订阅 ess/#    订阅 ess/+/status  订阅 #      订阅 +/+/alarm
```

发布者不知道谁在订阅，订阅者不知道谁在发布，Broker 是唯一中枢。
新增一个数据消费者不用改设备端代码——这是发布订阅对主从轮询的降维打击。

## QoS 1 时序（至少一次）

```
发布者                Broker                订阅者
  │  PUBLISH QoS1       │                     │
  │  packet_id=1        │                     │
  │────────────────────▶│  PUBLISH QoS1       │
  │                     │────────────────────▶│
  │  PUBACK id=1        │  PUBACK             │
  │◀────────────────────│◀────────────────────│
  │                     │                     │
  │  (若 PUBACK 丢失，超时后带 DUP=1 重发，   │
  │   订阅者可能收到两份 → 业务层要幂等)      │
```

## QoS 2 时序（恰好一次，四步握手）

```
发布者                Broker
  │  PUBLISH QoS2       │
  │────────────────────▶│
  │  PUBREC（收到）      │
  │◀────────────────────│
  │  PUBREL（释放）      │
  │────────────────────▶│
  │  PUBCOMP（完成）     │
  │◀────────────────────│
```

## CONNECT 报文结构（黄金帧拆解）

client_id=`ess-001`、Clean Session、Keep Alive=60：

```
10 13 │ 00 04 4D 51 54 54 │ 04 │ 02 │ 00 3C │ 00 07 65 73 73 2D 30 30 31
 │  │        │             │    │     │            │
 │  │        │             │    │     │            └ 载荷: 长度2B + "ess-001"
 │  │        │             │    │     └ Keep Alive = 60 秒
 │  │        │             │    └ 连接标志: Clean Session=1
 │  │        │             └ 协议级别 4 = MQTT 3.1.1
 │  │        └ 可变头: 长度2B + "MQTT"
 │  └ 剩余长度 0x13 = 19 字节
 └ 固定头: 类型 1 (CONNECT), 标志 0
```

## 遗嘱与在线状态

```
网关 ──CONNECT(遗嘱: ess/site1/gateway/status = "offline", retain)──▶ Broker
网关 ──PUBLISH status="online" retain──────────────────────────────▶ Broker
云平台 ─SUBSCRIBE status──▶ 立刻收到保留消息 "online"
        ⋮
网关掉电（TCP 异常断开，没发 DISCONNECT）
Broker ──代发遗嘱 status="offline"──▶ 所有订阅者
```

优雅断开（主动发 DISCONNECT）不触发遗嘱——这正是区分「正常关机」和「异常掉线」的机制。
