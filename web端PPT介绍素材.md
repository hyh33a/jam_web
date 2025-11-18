# 干扰对抗前端界面 - Web端技术架构PPT素材

##  **一、技术栈总览**

### **后端框架**
- **Django 4.2+** - Python Web应用框架，提供HTTP请求处理、路由管理、静态文件服务
- **Django Channels 4.0+** - WebSocket实时通信支持，基于ASGI协议
- **Daphne** - ASGI服务器，支持HTTP和WebSocket长连接
- **ASGI架构** - 异步应用服务器网关接口，支持高并发实时通信

### **前端技术**
- **原生HTML5 + CSS3 + JavaScript** - 无框架依赖，轻量级实现
- **Canvas API** - 高性能图形渲染（瀑布图、频谱图、仪表盘）
- **WebSocket原生API** - 实时双向通信
- **12栅格弹性布局系统** - 响应式面板布局
- **CSS Flexbox/Grid** - 现代化布局方案

---

##  **二、数据流转发架构**

### **双数据流链路架构**

系统采用**双数据流**设计，分别处理**资源监控数据**和**SPS频谱数据**：

#### **数据流1：MLU220资源监控数据流**
```
┌─────────┐    ┌──────────┐    ┌──────────────┐    ┌─────────┐    ┌──────────┐    ┌─────────────┐    ┌──────────┐
│ MLU220  │───→│ cnmon    │───→│ 资源监控数据  │───→│ HTTP    │───→│  Django  │───→│  WebSocket  │───→│  前端     │
│  设备   │    │ info     │    │  (解析处理)   │    │ POST    │    │ 视图层   │    │  Consumer   │    │  (仪表盘) │
└─────────┘    └──────────┘    └──────────────┘    └─────────┘    └──────────┘    └─────────────┘    └──────────┘
                                    ↓
                            cnmon_to_django_bridge.py
                                    ↓
                            POST /api/frames/ingest
```

#### **数据流2：电台SPS频谱数据流**
```
┌─────────┐    ┌──────────┐    ┌──────────────┐    ┌─────────┐    ┌──────────┐    ┌─────────────┐    ┌──────────┐
│  电台   │───→│ UDP      │───→│   SPS数据    │───→│ HTTP    │───→│  Django  │───→│  WebSocket  │───→│  前端     │
│(数据源) │    │(8898端口)│    │  (解析处理)   │    │ POST    │    │ 视图层   │    │  Consumer   │    │ (瀑布图)  │
└─────────┘    └──────────┘    └──────────────┘    └─────────┘    └──────────┘    └─────────────┘    └──────────┘
                                    ↓
                            udp_to_django_bridge.py
                                    ↓
                            POST /api/frames/ingest
```

### **详细流程说明**

#### **阶段1：数据采集与桥接 (数据源 → 桥接服务 → Django)**

**数据流1 - MLU220资源监控：**
1. **数据源**：MLU220设备通过cnmon info命令采集系统资源信息
2. **桥接服务**：`cnmon_to_django_bridge.py` 作为中间层
   - 执行cnmon info命令获取MLU220资源数据
   - 解析MLU核心、CPU核心使用率、系统状态等
   - 封装为资源监控数据格式
3. **数据推送**：通过HTTP POST发送到Django后端
   - 端点：`POST /api/frames/ingest`
   - 数据格式：`type: 'resource_data'`
   - 包含字段：`utilization`（MLU/CPU核心）、`system_status`（风扇/温度/功耗）、`threads`（线程信息）

**数据流2 - 电台SPS频谱：**
1. **数据源**：电台通过UDP协议发送SPS频谱数据
2. **桥接服务**：`udp_to_django_bridge.py` 作为中间层
   - 监听UDP端口8898接收原始SPS数据包
   - 解析UDP数据包，提取8通道SPS频谱值
   - 封装为标准帧数据格式
3. **数据推送**：通过HTTP POST发送到Django后端
   - 端点：`POST /api/frames/ingest`
   - 数据格式：`type: 'frame'`
   - 包含字段：`ts`（时间戳）、`src`（设备ID）、`seq`（帧序号）、`channels`（8通道数组）

#### **阶段2：后端处理 (Django Views → Channels)**
1. **视图层处理** (`core/views.py`):
   - 接收HTTP POST请求
   - 解析JSON数据
   - Token校验与设备ID匹配
   - 数据格式验证（8通道数组长度检查）
   - 写入内存缓存（`frame_cache`，最近200帧）
   
2. **Channel Layer广播**:
   - 通过`async_to_sync(channel_layer.group_send)`发送消息
   - 设备组：`frames_{device_id}`（单设备订阅）
   - 全局组：`frames_all`（所有设备订阅，调试用）
   - 消息类型：
     - `frame_message`: 帧数据消息
     - `resource_message`: 资源监控数据消息

#### **阶段3：WebSocket推送 (Consumer → Frontend)**
1. **WebSocket Consumer** (`core/consumers.py`):
   - `FrameConsumer`类继承`AsyncWebsocketConsumer`
   - 连接建立：客户端加入设备组
   - 消息接收：处理前端请求（快照请求、心跳ping）
   - 消息推送：将Channel Layer的消息转发给前端
   - 路由：`/ws/frames/<device_id>/` 或 `/ws/frames/all/`

2. **Channel Layer配置**:
   - 开发环境：`InMemoryChannelLayer`（单进程内存）
   - 生产环境：`RedisChannelLayer`（多进程/分布式，需Redis）

#### **阶段4：前端实时渲染 (WebSocket → Canvas)**
1. **WebSocket客户端** (`static/js/websocket_client.js`):
   - 建立WebSocket连接
   - 监听消息事件
   - 消息分发到对应处理模块

2. **主入口协调** (`static/js/main.js`):
   - 初始化各可视化组件
   - 接收WebSocket数据
   - 数据路由分发：
     - **资源监控数据** → `mlu220_monitor.js`（MLU/CPU仪表盘）
     - **SPS帧数据** → `waterfall.js`（8通道瀑布图渲染）
     - **拓扑数据** → `topology.js`（网络拓扑图）
     - **REM数据** → `rem_map.js`（频谱地图）
     - **压缩率数据** → `compression_chart.js`（压缩率曲线）

3. **Canvas渲染引擎**:
   - `waterfall.js`: Canvas 2D API绘制8通道瀑布流
   - `rem_map.js`: 热力图/色阶映射渲染
   - `gauge.js`: 环形仪表盘绘制（MLU/CPU核心）
   - `compression_chart.js`: 折线图/曲线图绘制

---

##  **三、系统架构特点**

### **后端架构优势**
- ✅ **异步非阻塞**：ASGI架构支持高并发WebSocket连接
- ✅ **轻量级**：无数据库依赖，内存缓存方案，快速响应
- ✅ **实时性强**：Channel Layer广播机制，毫秒级延迟
- ✅ **可扩展**：支持多设备、多进程部署（Redis Channel Layer）

### **前端架构优势**
- ✅ **原生实现**：无框架依赖，性能优异，加载速度快
- ✅ **模块化设计**：各功能组件独立，易于维护和扩展
- ✅ **Canvas高性能渲染**：直接操作像素，支持高频数据更新
- ✅ **响应式布局**：12栅格系统适配不同屏幕尺寸

### **通信协议**
- **UDP协议**：电台SPS数据接收（端口8898）
- **HTTP REST API**：桥接服务推送数据到Django (`POST /api/frames/ingest`)
- **WebSocket协议**：实时双向通信 (`ws://host/ws/frames/<device_id>/`)
- **JSON数据格式**：统一的消息体结构
- **Bearer Token认证**：设备接入安全验证

---

##  **四、核心功能模块**

### **实时监测模块**
- **SPS瀑布图**：8通道频谱实时滚动显示
- **网络拓扑图**：SVG动态节点/链路可视化
- **压缩率曲线**：交互语言压缩率趋势图

### **数据汇聚模块**
- **交互语言处理**：数据压缩与传输可视化
- **批量数据导出**：NDJSON格式保存

### **算法验证模块**
- **算法下发控制**：启动/停止算法（HTTP API）
- **算法性能监控**：部署次数、成功率统计

### **内嵌系统模块**
- **MLU220资源监控**：4个MLU核心 + 4个CPU核心仪表盘
- **系统状态监控**：风扇、温度、功耗、运行时间
- **线程监控**：实时线程状态跟踪

---

##  **五、安全机制**

1. **Token认证**：设备推送数据需Bearer Token验证
2. **设备ID匹配**：Token与设备ID绑定，防止数据伪造
3. **数据格式校验**：严格检查字段完整性和格式正确性

---

##  **六、关键技术点总结**

| 技术点 | 实现方式 | 用途 |
|--------|---------|------|
| **UDP数据接收** | Python socket.recvfrom | 电台SPS数据采集 |
| **桥接服务** | cnmon_to_django_bridge.py / udp_to_django_bridge.py | 协议转换与数据封装 |
| **WebSocket** | Django Channels + ASGI | 实时双向通信 |
| **Canvas渲染** | 原生Canvas 2D API | 高频数据可视化 |
| **内存缓存** | Python deque（200帧） | 首屏快照数据 |
| **消息广播** | Channel Layer Group | 多客户端同步 |
| **Token认证** | Bearer Token机制 | 设备接入安全 |
| **12栅格布局** | CSS Grid系统 | 响应式面板布局 |

---

##  **七、性能指标**

- **延迟**：设备推送 → 前端显示 < 100ms
- **吞吐量**：支持多设备并发推送（Channel Layer分布式）
- **渲染帧率**：Canvas绘制支持60FPS流畅显示
- **内存占用**：前端轻量级，后端内存缓存可控（每设备200帧）

---

**总结**：采用**双数据流架构**设计，通过桥接服务（cnmon/UDP）将异构数据源统一接入Django后端，再经由Channels WebSocket实时推送到前端Canvas渲染。系统具备协议转换、数据封装、异步通信、高性能渲染等特点，模块化设计、无数据库依赖，轻量且易扩展。

### **数据流总结**
- **数据流1（资源监控）**：MLU220 → cnmon info → 桥接服务 → HTTP POST → Django → WebSocket → 前端仪表盘
- **数据流2（SPS频谱）**：电台 → UDP(8898) → 桥接服务 → HTTP POST → Django → WebSocket → 前端瀑布图

