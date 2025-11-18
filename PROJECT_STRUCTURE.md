# 项目结构说明

## 目录结构

### 核心目录

#### `core/` - Django核心应用
- **作用**：Django应用，处理HTTP API和WebSocket通信
- **文件说明**：
  - `views.py` - HTTP API视图，接收设备数据并转发到WebSocket
  - `consumers.py` - WebSocket消费者，处理WebSocket连接和数据推送
  - `routing.py` - WebSocket路由配置
  - `urls.py` - HTTP API路由配置
  - `apps.py` - Django应用配置

#### `sps_visualization/` - Django项目配置
- **作用**：Django项目主配置目录
- **文件说明**：
  - `settings.py` - Django项目配置（应用、中间件、Channel Layer等）
  - `urls.py` - 项目根URL路由配置
  - `asgi.py` - ASGI配置，支持HTTP和WebSocket协议
  - `wsgi.py` - WSGI配置（传统HTTP）

#### `static/` - 静态文件
- **作用**：存放前端静态资源
- **子目录**：
  - `css/` - 样式文件
  - `js/` - JavaScript文件
  - `images/` - 图片资源

#### `templates/` - 模板文件
- **作用**：存放HTML模板
- **文件**：
  - `index.html` - 主页面模板

### 数据目录

#### `data_IQ/` - IQ数据存储
- **作用**：存储IQ数据和处理结果
- **子目录**：
  - `fft_results/` - FFT处理结果
  - `rem_results/` - REM地图处理结果

#### `database_实测/` - 实测数据
- **作用**：存储实际测试数据（JSON格式）

### 脚本文件

#### 数据采集脚本
- `cnmon_to_django_bridge.py` - MLU220设备数据采集脚本，采集系统资源数据并通过HTTP POST发送到Django服务器

#### 数据处理脚本
- `generate_iq_data.py` - 生成IQ数据
- `generate_rem_map.py` - 生成REM地图
- `process_fft.py` - FFT数据处理

#### 测试脚本
- `test_push.py` - 测试数据推送

## 数据流向

1. **MLU220设备** → `cnmon_to_django_bridge.py` → HTTP POST → Django `core/views.py`
2. **Django views.py** → Channel Layer → `core/consumers.py` → WebSocket → 前端浏览器
3. **前端浏览器** → WebSocket → `core/consumers.py` → 处理并返回

## 关键配置

- **Django服务器地址**：`192.168.137.88:8000`（在`cnmon_to_django_bridge.py`中配置）
- **HTTP API端点**：`/api/frames/ingest`（设备推送数据）
- **WebSocket端点**：`/ws/frames/<device_id>/`（前端连接）

