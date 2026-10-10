# NetPulse: 轻量级网络准入 (NAC) 产品设计与技术方案 V3

## 一、 产品定位与核心目标

**NetPulse**（网络脉搏）是一款专为中小企业及分支机构打造的轻量级、无 Agent、易部署的企业级网络准入控制系统。旨在解决因私接设备、非法终端接入带来的安全隐患，实现“实时监控、违规阻断、自动化运维”。

---

## 二、 核心架构与技术栈选型

* **后端语言**：Python 3.10+  
* **Web 框架**：FastAPI（高性能、异步 API 交互）  
* **网络与协议交互**：  
  * **PySNMP**：实现 SNMP Trap 监听服务及 MIB 报文解析。  
  * **Netmiko**：多厂商交换机 SSH 自动化交互与 CLI 配置下发（支持思科、华为、华三、锐捷等）。  
* **异步任务与调度**：Celery \+ Redis（支撑并发阻断、配置备份及定时对账巡检）  
* **数据库与 ORM**：SQLAlchemy（完美适配 PostgreSQL 及国产达梦数据库 DM8）  
* **前端展现**：Vue.js \+ Element Plus \+ Vis-network（全网拓扑与物理网口面板交互）  
* **部署形态**：Docker / Docker Compose 容器矩阵（API, Worker, Beat, Trap Listener, Nginx 静态代理）

---

## 三、 核心功能模块与后台菜单规划

### 1\. 首页 / 仪表盘 (Dashboard)

* **系统总览**：纳管交换机总数、在线终端数、白名单总数、今日拦截非法接入次数。  
* **实时态势**：全网告警滚动播报、拓扑健康状态概览、违规接入趋势图。

### 2\. 资产与拓扑管理 (Assets & Topology)

* **交换机纳管**：交换机列表、添加/编辑交换机、SSH/SNMP 凭证统一管理。  
* **网络拓扑图**：基于 LLDP/CDP 协议自动生成的全网物理拓扑、设备间连接链路可视化展示。  
* **端口状态监控**：交换机网口状态列表（ifIndex, ifName, Description, Admin/Oper 状态）。  
* **配置备份中心**：交换机配置文件定时备份、历史版本对比与内容回溯。  
* **网口面板与上下行钻取**：点击交换机可展开物理网口面板矩阵，支持网口状态实时查看，向下钻取端口终端设备，向上追踪上行链路。

### 3\. 终端台账与白名单 (Device Ledger & White-list)

* **入网设备台账**：全网终端清单（包含 MAC 地址、IP 地址、主机名、设备类型、自动识别指纹、所属部门、责任人、当前接入交换机及网口、在线状态、首次与最后活跃时间）。  
* **白名单管理**：全局 MAC 白名单列表、单个录入、批量导入/导出、授权有效期管理。  
* **精细化绑定策略**：支持“MAC 与指定交换机、指定网口”的绑定策略配置。

### 4\. 准入监控与阻断中心 (NAC Monitoring & Blocking)

* **实时事件监听**：SNMP Trap 接收服务状态监控、实时事件报文流查看。  
* **违规阻断记录**：非法终端接入与阻断历史、关联交换机及网口详情、支持一键“解除阻断/手动放行”。  
* **策略引擎配置**：违规阻断联动动作设置（如自动下发 `shutdown` 命令关闭端口、或动态切换至隔离 VLAN 等）。

### 5\. 日志审计与告警 (Logs & Alerts)

* **接入审计日志**：终端上下线日志、白名单命中日志、违规拦截全量审计轨迹、MAC/IP 历史轨迹追踪。  
* **系统操作日志**：管理员登录、白名单变更、交换机纳管等后台操作审计。  
* **多渠道告警配置**：对接企业微信、钉钉、邮件的告警通知规则、接收人与触发条件设置。

### 6\. 系统设置 (System Settings)

* **异步任务管理**：Celery 异步任务队列运行状态监控、定时对账巡检与配置备份任务调度查看。  
* **用户与权限**：后台管理员账号、角色管理与细粒度权限分配。  
* **系统参数配置**：SNMP Trap 监听端口设置、全局默认社区名/V3 密钥管理、网段扫描范围定义。

---

## 四、 社区开源高级特性借鉴

1. **MAC / IP 历史轨迹追踪与溯源**（借鉴自 Netdisco）：记录终端在全网各交换机端口间的移动轨迹与时间轴。  
2. **终端指纹与自动分类识别**（借鉴自 PacketFence / Netdisco）：通过 MAC OUI 及 DHCP 特征自动为主机打标分类。  
3. **IP-MAC-Port 绑定对账与冲突告警**（借鉴自 Netdisco）：定期对账 ARP 与 MAC 表，防范 MAC 仿冒与 IP 冲突。

---

## 五、 对外集成接口规范 (OA / ITSM 系统联动)

为满足内网环境下 OA 审批、资产及工单系统与 NetPulse 的联动需求，系统提供了一套标准、安全的 RESTful 开放接口（鉴权采用 Bearer Token）：

### 1\. OA 审批通过后同步添加白名单接口

* **请求方式**：`POST /api/v1/external/whitelists`  
* **功能说明**：OA 审批通过后自动调用，将设备 MAC 写入白名单并联动策略引擎放行。  
* **请求体示例 (JSON)**：  
    
  {  
    
    "mac\_address": "AA-BB-CC-DD-EE-FF",  
    
    "device\_name": "研发部-张三的笔记本",  
    
    "device\_type": "Windows Laptop",  
    
    "department": "研发部",  
    
    "owner": "张三",  
    
    "bind\_type": "global",  
    
    "approval\_ticket\_id": "OA-2026-100801"  
    
  }

### 2\. 设备停用/退库时同步注销白名单接口

* **请求方式**：`PUT /api/v1/external/whitelists/{mac_address}/status`  
* **功能说明**：员工离职或设备报废时，OA 触发停用，接口同步将白名单置为失效并触发端口隔离。  
* **请求体示例 (JSON)**：  
    
  {  
    
    "action": "suspend",  
    
    "reason": "员工离职，设备收回退库",  
    
    "approval\_ticket\_id": "OA-2026-109923"  
    
  }

### 3\. 设备实时状态与位置查询接口

* **请求方式**：`GET /api/v1/external/devices/{mac_address}`  
* **功能说明**：供 ITSM 或资产系统随时查询某台电脑当前接入的交换机、网口及在线状态。

### 4\. 手动解除端口阻断接口

* **请求方式**：`POST /api/v1/external/ports/unblock`  
* **功能说明**：运维人员在工单系统中确认误报后，一键恢复交换机端口。  
* **请求体示例 (JSON)**：  
    
  {  
    
    "switch\_ip": "192.168.1.254",  
    
    "port\_name": "GigabitEthernet0/5",  
    
    "operator": "admin",  
    
    "ticket\_id": "IT-2026-8831"  
    
  }

---

## 六、 核心代码实现框架参考

### 1\. SQLAlchemy 跨数据库 ORM 模型定义

支持 PostgreSQL 及达梦数据库 (DM8)：

from datetime import datetime

from sqlalchemy import Column, Integer, String, Text, BigInteger, DateTime, ForeignKey, UniqueConstraint

from sqlalchemy.orm import declarative\_base

Base \= declarative\_base()

class SwitchModel(Base):

    \_\_tablename\_\_ \= 'switches'

    id \= Column(Integer, primary\_key=True, autoincrement=True)

    name \= Column(String(100), nullable=False)

    ip\_address \= Column(String(50), nullable=False, unique=True)

    vendor \= Column(String(50))

    model \= Column(String(100))

    snmp\_version \= Column(String(10), default='v2c')

    snmp\_community \= Column(String(100))

    ssh\_port \= Column(Integer, default=22)

    ssh\_username \= Column(String(50))

    ssh\_password\_encrypted \= Column(String(255))

    status \= Column(String(20), default='online')

    last\_backup\_time \= Column(DateTime, nullable=True)

    created\_at \= Column(DateTime, default=datetime.utcnow)

    updated\_at \= Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

class WhitelistModel(Base):

    \_\_tablename\_\_ \= 'whitelists'

    id \= Column(Integer, primary\_key=True, autoincrement=True)

    mac\_address \= Column(String(17), nullable=False, unique=True)

    device\_name \= Column(String(100), nullable=True)

    device\_type \= Column(String(50), nullable=True)

    department \= Column(String(50), nullable=True)

    owner \= Column(String(50), nullable=True)

    bind\_type \= Column(String(20), default='global')

    switch\_id \= Column(Integer, ForeignKey('switches.id', ondelete='SET NULL'), nullable=True)

    port\_name \= Column(String(50), nullable=True)

    status \= Column(String(20), default='active')

    created\_at \= Column(DateTime, default=datetime.utcnow)

    updated\_at \= Column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)

class DeviceLedgerModel(Base):

    \_\_tablename\_\_ \= 'device\_ledger'

    id \= Column(Integer, primary\_key=True, autoincrement=True)

    mac\_address \= Column(String(17), nullable=False, unique=True)

    ip\_address \= Column(String(50), nullable=True)

    hostname \= Column(String(100), nullable=True)

    vendor\_oui \= Column(String(100), nullable=True)

    device\_type \= Column(String(50), nullable=True)

    department \= Column(String(50), nullable=True)

    owner \= Column(String(50), nullable=True)

    current\_switch\_id \= Column(Integer, ForeignKey('switches.id', ondelete='SET NULL'), nullable=True)

    current\_port\_name \= Column(String(50), nullable=True)

    status \= Column(String(20), default='online')

    first\_seen \= Column(DateTime, default=datetime.utcnow)

    last\_seen \= Column(DateTime, default=datetime.utcnow)