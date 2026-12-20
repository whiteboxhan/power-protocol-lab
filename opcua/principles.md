# OPC UA 原理深挖

## 分层：三层连接各管一件事

```
服务层    Read/Write/Browse/Subscription/Call，节点+属性寻址
会话层    CreateSession/ActivateSession，用户认证，会话超时
安全层    OpenSecureChannel，安全策略/证书/令牌，签名加密
传输层    UA-TCP Hello/ACK 协商缓冲区，消息分块（F/C/A）
```

安全通道和会话是分开的：通道管"这条连接可不可信"（证书+加密），
会话管"你是谁、能干什么"（用户令牌+权限）。通道断了会话可迁移
到新通道续用，这是 OPC UA 抗断线设计的一部分。

## UA-TCP：Hello 先行

连接（默认端口 4840）后客户机先发 Hello：`HEL F 总长 协议版本
接收缓冲 发送缓冲 最大消息 最大分块 端点URL`，服务器回 ACK
（同字段无 URL）取较小缓冲。之后每条消息头固定 8 字节：
3 字符类型（HEL/ACK/OPN/MSG/CLO/ERR）+ 分块标志
（F 最终块、C 中间块、A 中止）+ uint32 小端总长（含头）。
大消息按协商缓冲切块，接收方拼齐再处理。

## SecureChannel：OPN 开通道

OPN 消息在服务体外多一层安全头：通道号 + 安全策略 URI
（如 `http://opcfoundation.org/UA/SecurityPolicy#None`）+
发送者证书 + 接收者证书指纹，再跟序列号/请求号。
服务体是 OpenSecureChannelRequest（类型 446）：请求类型
Issue/Renew、安全模式（None=1/Sign=2/SignAndEncrypt=3）、
客户端随机数、请求寿命。应答（449）发通道号与安全令牌
（令牌号+修订寿命），令牌到期前要 Renew 换新令牌，
之后 MSG 消息头带通道号+令牌号+递增序列号。
策略 None 时无签名加密，只适合内网调试；生产用
Basic256Sha256 等策略，消息体签名/加密且带填充。

## Session：认证与超时

CreateSession（461）交换端点、会话名、客户端随机数与证书，
服务器回会话号、认证令牌、修订超时；ActivateSession（467）
带用户令牌（匿名/用户名密码/X509 证书/JWT）激活。
之后每个请求的 RequestHeader 带认证令牌 NodeId。
会话有超时：长时间无请求（靠 Publish 保活）会被回收，
再发服务回 Bad_SessionIdInvalid（0x80250000）。

## 节点模型：地址空间

服务器把设备数据建模成节点图：Object 节点组织层级
（Server → Objects → 设备 → 变量），Variable 节点带值，
Method 节点可调用，引用（Organizes/HasComponent/HasProperty）
连边。每个节点有属性集：NodeId(1)、NodeClass(2)、
BrowseName(3, QualifiedName)、DisplayName(4, LocalizedText)、
Value(13)、DataType(14)、AccessLevel(17) 等。
Browse 从根节点（i=84）逐层展开就能发现全部点表——
这是 OPC UA 相对 Modbus 最大的优势：自描述、可发现。

## NodeId 编码：四种形式自动选短

| 形式 | 首字节 | 布局 | 例 |
|---|---|---|---|
| 两字节 | 00 | id(1) | i=84 根节点 → `00 54` |
| 四字节 | 01 | ns(1)+id(uint16) | Read 服务 631 → `01 00 77 02` |
| 数值型 | 02 | ns(uint16)+id(uint32) | ns=2;i=1001 |
| 字符串型 | 03 | ns(uint16)+String | ns=2;s=Boiler.Temperature |

另有 GUID 型（04）与 ByteString 型（05）。ExpandedNodeId 在
首字节高位加标志，可带命名空间 URI 与服务器索引，跨服务器引用用。
命名空间：0=OPC UA 标准，1=服务器本地，2 起是应用/厂商模型；
ns 索引以服务器 NamespaceArray 为准，同一 URI 在不同服务器
索引可能不同，客户机应按 URI 查索引、不要写死。

## Variant 与 DataValue

Variant 首字节掩码：低 6 位内置类型号（1 Boolean、4 Int16、
6 Int32、7 UInt32、10 Float、11 Double、12 String、13 DateTime、
17 NodeId、20 QualifiedName、21 LocalizedText），bit7=数组
（后跟 int32 个数逐个值），bit6=带数组维度。String 是
int32 长度+UTF-8，-1 表示空（null），与长度 0 的空串不同。
DateTime 是 1601 年起的 100ns 计数 int64。
Read 应答每项是 DataValue：掩码（bit0 有值、bit1 有状态、
bit2 源时间戳、bit3 服务器时间戳）+ Variant + StatusCode +
时间戳。逐项状态是关键：一个节点不存在只坏那一项
（Bad_NodeIdUnknown 0x80340000），整包仍成功。

## Read/Write 服务字节

ReadRequest（631）：服务 NodeId + RequestHeader（认证令牌+
时间戳+请求句柄+诊断+审计+超时+附加头）+ MaxAge(double，
允许的缓存年龄毫秒) + TimestampsToReturn + ReadValueId 数组
（NodeId+属性号+IndexRange+DataEncoding）。
WriteRequest（673）同理换成 WriteValue 数组（多带 DataValue），
应答（676）是与请求逐项对应的 StatusCode 数组。
请求句柄由客户机自选、应答原样带回做配对；请求号在
SecureChannel 层做消息配对，两层别混。
