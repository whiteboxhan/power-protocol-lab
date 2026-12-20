# OPC UA 进阶扩展

## 订阅：别轮询，要推送

CreateSubscription（787）建订阅（发布间隔、保活计数、寿命），
CreateMonitoredItems 把节点挂上去（采样间隔、死区过滤），
之后客户机不断发 Publish 请求"挂着"，数据变化或保活到期时
服务器在 PublishResponse 里带通知回来。死区（绝对/百分比）
能滤掉模拟量抖动。储能/光伏点表上万点时，订阅+死区是
带宽与实时性的关键；轮询 Read 只适合少量慢变量。

## 方法调用

Method 节点用 Call 服务（703）调用：对象 NodeId + 方法 NodeId +
输入参数 Variant 数组，应答带逐项状态与输出参数。
启停机、复位、参数下装这类"动作"应建模成方法而不是写变量，
语义清晰且能带参数校验。

## 历史与报警

- **历史访问**：HistoryRead（664）按时间范围读归档值，
  服务器需支持 Historian；没有归档时回 Bad_HistoryOperationUnsupported。
- **报警与条件**：Condition 节点 + 事件订阅，报警确认/ shelving
  都有标准方法。事件靠 MonitoredItem 的事件过滤器订阅，
  与数据变化订阅同一套 Publish 通道。

## 安全实践

- 策略分级：None（明文，仅调试）、Sign（签名防篡改）、
  SignAndEncrypt（签名+加密）。生产至少 Sign，跨网段必须加密。
- 证书信任：双方 X509 应用证书要互加信任列表，首次连接
  Bad_SecurityChecksFailed 多半是证书未信任，先导出互加再重试。
- 用户令牌：匿名只给只读；用户名密码必须走加密通道或
  密码本身加密传输；高安全场景用 X509/JWT。
- 令牌续期：SecureChannel 令牌寿命（常见 1 小时）到期前
  发 Renew 的 OPN，忘了续期连接会被服务器关掉。

## 信息模型与配套规范

OPC UA 的野心是语义互操作：DI（设备）、ADI（分析仪器）、
PLCopen、IEC 61850 映射、光伏/储能相关配套规范把点表结构
标准化。看到 ns URI 里有厂商/规范名，就知道这棵节点树
按哪套模型建的。客户机按 NamespaceArray 的 URI 定位模型，
不要写死 ns 索引。

## 与 Modbus / IEC 61850 对照

| | Modbus | OPC UA | IEC 61850 |
|---|---|---|---|
| 模型 | 寄存器地址 | 节点树+语义 | 逻辑设备/节点/数据对象 |
| 发现 | 靠点表文档 | Browse 自发现 | SCL 文件+在线浏览 |
| 安全 | 无（Modbus/TLS 除外） | 证书+加密+用户认证 | TLS+RBAC（62351） |
| 推送 | 无，轮询 | 订阅 Publish | 报告控制块 GOOSE/SV |

## 常见坑

- **ns 索引写死**：同一模型在不同服务器 ns 索引不同，
  启动时读 NamespaceArray（i=2255）按 URI 换算。
- **String 空值**：长度 -1 是 null、0 是空串，解析别混；
  数组长度 -1 是空数组，同样合法。
- **StatusCode 逐项看**：Read 整包成功不代表每项 Good，
  必须逐项查 DataValue 状态；只看第一个值会漏掉坏点。
- **时间戳纪元**：DateTime 从 1601 年起 100ns 计数，
  当 Unix 时间解析会差 369 年。
- **请求句柄 vs 请求号**：句柄在 RequestHeader（服务层配对），
  请求号在 SecureChannel 头（消息层配对），日志排查别对错。
- **会话超时**：不发 Publish 保活，会话被回收后所有服务
  回 Bad_SessionIdInvalid，要重建会话（通道可复用）。
- **写类型不匹配**：节点是 Double 就别写 Float/Int32，
  多数服务器不做隐式转换，回 Bad_TypeMismatch。
- **分块拼包**：大应答按缓冲切成 C 块+末尾 F 块，
  只读一包 TCP 就解析必然截断，要按消息头总长收齐。
