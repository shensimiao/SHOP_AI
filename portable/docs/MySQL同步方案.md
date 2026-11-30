# MySQL 同步方案

看板作为主库写入 MySQL，虚拟机/独立桌面的客服插件从 MySQL 读取商品映射、话术库与配置。

## 一、建库与账号

在 MySQL 8.0 执行：

```sql
CREATE DATABASE IF NOT EXISTS shoppulse DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
CREATE USER IF NOT EXISTS 'shoppulse'@'%' IDENTIFIED BY '强密码';
GRANT SELECT, INSERT, UPDATE, DELETE, CREATE, ALTER ON shoppulse.* TO 'shoppulse'@'%';
FLUSH PRIVILEGES;
```

> 虚拟机与宿主机要能互通 3306；只在内网开放，不要暴露公网。

## 二、看板配置

复制 `data/mysql.example.json` 为 `data/mysql.json`：

```json
{
  "host": "192.168.1.10",
  "port": 3306,
  "user": "shoppulse",
  "password": "强密码",
  "database": "shoppulse",
  "charset": "utf8mb4"
}
```

也可用环境变量：`SHOPPULSE_MYSQL_URL=mysql://user:pass@host:3306/shoppulse`。

## 三、建表与同步

```bat
python tools\mysql_sync.py --init      :: 建表
python tools\mysql_sync.py --push      :: 推送店铺/商品/订单/售后/客服映射
python tools\mysql_sync.py --status    :: 查看连接与行数
```

看板「数据管理 → MySQL 同步」也有「检查连接 / 立即同步」。

建议宿主机每 5 分钟推一次（任务计划或常驻脚本）。

## 四、表结构

| 表 | 内容 |
| --- | --- |
| `sp_shops` | 店铺 |
| `sp_products` | 商品库（含 1688 offer_id、成本、售价、库存、店铺） |
| `sp_orders` | 订单 |
| `sp_aftersales` | 售后 |
| `sp_cs_mapping` | 客服商品映射（PDD goods_id → 1688 offer） |
| `sp_kv` | 话术库、自动回复配置 |
| `sp_sync_meta` | 最近同步时间与行数 |

## 五、虚拟机拉取

在虚拟机工作区：

```bat
python tools\mysql_sync.py --pull-cs
```

会写入：

- `output\商品映射表.json`
- `data\话术库.json`
- `data\自动回复配置.json`

建议每 15–30 秒跑一次（任务计划），或在客服插件启动前跑一次。

## 六、与 C 方案的关系

- **推荐 MySQL**：多机、跨网段、可审计；
- 共享目录仅作备用：`tools/cs_bundle_export.py` / `import.py`。

## 七、v2 表结构（2026-11 迁移）

```text
sp_shops          + platform/pdd_shop_id/status/created_at（补 3 个店）
sp_products       保留 JSON shop_ids 过渡
sp_product_shop   商品↔店铺多对多（481 行）
sp_orders         + shop_id，按店铺名回填（224/224 已关联）
sp_aftersales     + shop_id（49/49 已关联）
sp_cs_mapping     + product_id，按 offer_id 关联商品（53 条已挂）
sp_cs_scripts     话术按意图存储（替代 sp_kv 整段 JSON）
sp_cs_auto_config 自动回复配置 kv
sp_cs_inbox       客服会话消息（msg_key 去重）
sp_cs_log         自动回复日志
```

迁移脚本：`python tools\mysql_migrate_v2.py`（可重复执行）。

## 八、安全

- MySQL 账号只给 `shoppulse` 库权限；
- 密码只存本机 `data/mysql.json`，不要提交 Git；
- 不开公网 3306；需要远程用 VPN / SSH 隧道；
- 客服插件仍遵守：只用商品/订单信息、不表明人工身份。
