# OPC UA 图解

## 图 1：消息结构（Read 请求）

```
4D 53 47 46 │ 94 00 00 00 │ 01.. │ 01.. │ 02.. │ 02.. │ 01 00 77 02 │ RequestHeader │ 参数…
 "MSG"  F      总长=0x94     通道号 令牌号 序列号 请求号  服务631=Read
 └─ UA-TCP 头(8) ─┘ └──── SecureChannel 头(16) ────┘ └────── 服务体 ──────┘
```

Hello：`HEL F 总长 协议版本 收缓冲 发缓冲 最大消息 最大分块 URL长度 URL`
ACK：同上无 URL。OPN：`OPN F 总长 通道号 策略URI 证书 指纹 序列号 请求号 服务446 …`

## 图 2：建连时序

```
客户机                              服务器(:4840)
  │  Hello（缓冲区/端点URL）            │
  │ ──────────────────────────────────▶│
  │  Acknowledge（协商后缓冲）          │
  │ ◀──────────────────────────────────│  UA-TCP 通
  │  OPN OpenSecureChannel(446)        │
  │ ──────────────────────────────────▶│
  │  OPN 应答（通道号+令牌+寿命）        │
  │ ◀──────────────────────────────────│  安全通道通
  │  MSG CreateSession(461)            │
  │ ──────────────────────────────────▶│
  │  MSG ActivateSession(467,用户令牌)  │
  │ ──────────────────────────────────▶│  会话激活
  │  MSG Read(631) 温度/设定值          │
  │ ──────────────────────────────────▶│
  │  MSG ReadResponse(634) DataValue[] │
  │ ◀──────────────────────────────────│
  │  MSG Write(673) / 订阅 Publish     │
  │ ──────────────────────────────────▶│
```

## 图 3：节点树（地址空间）

```
RootFolder (ns=0;i=84)
└─ Objects (i=85)
   └─ Boiler (ns=2;s=Boiler)            [Object]
      ├─ Temperature = 86.5 ℃           [Variable, 只读]
      ├─ Pressure    = 1.02 MPa          [Variable, 只读]
      ├─ Setpoint    = 90.0 ℃           [Variable, 可写]
      ├─ Running     = true              [Variable, 可写]
      └─ CycleCount  = 123456            [Variable, ns=2;i=1001]
Server (ns=0;i=2253) ─ State (i=2261) = 0 Running
```

## 图 4：Variant 编码速览

```
0B 00 00 00 00 00 A0 55 40    Double 86.5
01 01                          Boolean true
07 40 E2 01 00                 UInt32 123456
0C 05 00 00 00 68 65 6C 6C 6F String "hello"
8B 02 00 00 00 <double><double> Double 数组[2]
11 03 02 00 12 00 00 00 Boiler..  Variant(NodeId) ns=2;s=Boiler.Temperature（Variant 内）
```
