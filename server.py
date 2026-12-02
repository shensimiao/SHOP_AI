# -*- coding: utf-8 -*-
"""店脉本地服务：静态看板 + 订单同步 API + 定时同步。"""
import json
import os
import socketserver
import sys
import threading
import time
import urllib.parse
import webbrowser
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer

import sync_engine as engine
import integrations
import license as license_mod
import store
import version
import auth
import updater
import diagnostics
import reports
import mysql_store
import inventory
import purchasing
import tickets
import marketing

ROOT = os.environ.get("SHOPPULSE_ROOT") or os.path.dirname(os.path.abspath(__file__))
PORT = 8787
STARTED_AT = time.time()


class ApiError(Exception):
    pass


def _json_bytes(obj):
    return json.dumps(obj, ensure_ascii=False).encode("utf-8")


class Handler(SimpleHTTPRequestHandler):
    server_version = "ShopPulse/1.1"

    def __init__(self, *args, **kwargs):
        super().__init__(*args, directory=ROOT, **kwargs)

    # ---------- utils ----------
    def log_message(self, fmt, *args):
        pass

    def _send_json(self, obj, status=200):
        body = _json_bytes(obj)
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(body)

    def _ok(self, data=None, **extra):
        payload = {"ok": True, "data": data if data is not None else {}}
        payload.update(extra)
        self._send_json(payload)

    def _fail(self, message, status=400):
        self._send_json({"ok": False, "error": message}, status)

    def _body(self):
        try:
            length = int(self.headers.get("Content-Length") or 0)
        except ValueError:
            length = 0
        if length <= 0:
            return {}
        if length > 25 * 1024 * 1024:
            raise ApiError("请求体过大（文件建议小于 10MB）")
        raw = self.rfile.read(length)
        try:
            return json.loads(raw.decode("utf-8"))
        except (ValueError, UnicodeDecodeError):
            raise ApiError("请求体不是合法 JSON")

    def _query(self):
        parsed = urllib.parse.urlparse(self.path)
        qs = urllib.parse.parse_qs(parsed.query)
        return parsed.path, {k: v[0] for k, v in qs.items()}

    def end_headers(self):
        if self.path.endswith((".html", ".js", ".css")):
            self.send_header("Cache-Control", "no-cache")
        super().end_headers()

    # ---------- auth ----------
    def _user(self):
        header = self.headers.get("Authorization") or ""
        token = header[7:].strip() if header.lower().startswith("bearer ") else ""
        return auth.verify(token) if token else None

    # ---------- GET ----------
    def do_GET(self):
        path, q = self._query()
        try:
            user = self._user()
            if path == "/api/auth/me":
                self._ok({"user": user, "required": auth.auth_required()})
                return
            if path == "/api/users":
                if not user or auth.role_level(user.get("role")) < 30:
                    self._fail("需要管理员登录", 401)
                    return
                self._ok(auth.list_users())
                return
            if path == "/api/audit":
                if not user or auth.role_level(user.get("role")) < 30:
                    self._fail("需要管理员登录", 401)
                    return
                doc = store.load_document("audit", {"items": []}) or {"items": []}
                self._ok(doc.get("items", [])[-200:][::-1])
                return
            if path == "/api/diagnostics/download":
                if auth.auth_required() and (not user or auth.role_level(user.get("role")) < 30):
                    self._fail("需要管理员登录", 401)
                    return
                try:
                    p = diagnostics.resolve(q.get("name") or "")
                except ValueError as exc:
                    self._fail(str(exc), 404)
                    return
                data = open(p, "rb").read()
                self.send_response(200)
                self.send_header("Content-Type", "application/zip")
                self.send_header("Content-Disposition", "attachment; filename=%s" % os.path.basename(p))
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)
                return
            if path.startswith("/api/") and auth.auth_required() and path not in ("/api/version", "/api/update/check"):
                if not user:
                    self._fail("请先登录", 401)
                    return
            if path == "/api/status":
                state = engine.get_state()
                self._ok({"state": state, "summary": engine.summary(), "now": engine.now_text()})
            elif path == "/api/orders":
                rows = engine.query("orders", q.get("platform"), q.get("account"), q.get("status"),
                                    q.get("q"), int(q.get("limit") or 500))
                self._ok(rows)
            elif path == "/api/aftersales":
                rows = engine.query("aftersales", q.get("platform"), q.get("account"), q.get("status"),
                                    q.get("q"), int(q.get("limit") or 500))
                self._ok(rows)
            elif path == "/api/ping":
                self._ok({"app": "shoppulse", "uptime": round(time.time() - STARTED_AT)})
            elif path == "/api/products":
                self._ok(engine.load_product_library())
            elif path == "/api/shops":
                self._ok(engine.load_shop_library())
            elif path == "/api/refunds":
                try:
                    self._ok(mysql_store.list_refunds())
                except Exception as exc:  # noqa: BLE001
                    self._fail("退款读取失败：" + str(exc)[:200], 400)
            elif path == "/api/orders-multi":
                platform = (q.get("platform") or "").strip() or None
                try:
                    self._ok(mysql_store.list_orders(platform=platform))
                except Exception as exc:  # noqa: BLE001
                    self._fail("订单读取失败：" + str(exc)[:200], 400)
            elif path == "/api/aftersale-map":
                try:
                    self._ok(mysql_store.list_aftersale_map())
                except Exception as exc:  # noqa: BLE001
                    self._fail("映射库读取失败：" + str(exc)[:200], 400)
            elif path == "/api/mysql/status":
                self._ok(mysql_store.status())
            elif path == "/api/inventory":
                self._ok({"items": inventory.list_items(q.get("q") or "",
                                                        q.get("low") in ("1", "true")),
                          "logs": inventory.logs(80)})
            elif path == "/api/suppliers":
                self._ok(purchasing.list_suppliers())
            elif path == "/api/purchases":
                self._ok(purchasing.list_purchases())
            elif path == "/api/tickets":
                self._ok(tickets.list_tickets(q.get("q") or "", q.get("status") or ""))
            elif path == "/api/marketing":
                self._ok(marketing.summary(int(q.get("days") or 30)))
            elif path == "/api/integrations":
                self._ok(integrations.status())
            elif path == "/api/license":
                self._ok(license_mod.status())
            elif path == "/api/backup":
                self._ok(store.backup_status())
            elif path == "/api/version":
                self._ok(version.current())
            elif path == "/api/update/check":
                self._ok(version.check())
            elif path == "/api/update/status":
                self._ok(updater.status())
            elif path == "/api/reports/profit":
                self._ok(reports.build(int(q.get("days") or 30)))
            elif path == "/api/ops/stats":
                summary = engine.summary()
                b = store.backup_status()
                self._ok({
                    "version": version.current(),
                    "license": license_mod.status(),
                    "users": len(auth.list_users()),
                    "shops": len(engine.load_shop_library()),
                    "products": len(engine.load_product_library()),
                    "orders": summary.get("orders", 0),
                    "aftersales": summary.get("aftersales", 0),
                    "backups": len(b.get("items") or []),
                })
            elif path == "/api/integrations/job":
                j = integrations.job(q.get("id") or "")
                self._ok(j) if j else self._fail("任务不存在", 404)
            else:
                if path.startswith("/api/"):
                    self._fail("接口不存在", 404)
                else:
                    # 默认页面
                    if path in ("/", ""):
                        self.path = "/index.html"
                    super().do_GET()
        except ApiError as e:
            self._fail(str(e), 400)
        except Exception as e:  # noqa: BLE001
            diagnostics.log_error("%s %s" % (self.command, path))
            self._fail("服务异常：%s" % e, 500)

    # ---------- POST ----------
    def do_POST(self):
        path, _q = self._query()
        try:
            body = self._body()
            user = self._user()
            if path == "/api/auth/login":
                try:
                    self._ok(auth.login(str(body.get("username") or ""), str(body.get("password") or "")))
                except ValueError as exc:
                    self._fail(str(exc), 401)
                return
            if path == "/api/auth/logout":
                self._ok({})
                return
            if path == "/api/auth/password":
                if not user:
                    self._fail("请先登录", 401)
                    return
                try:
                    self._ok(auth.change_password(user["id"], str(body.get("old") or ""), str(body.get("new") or "")))
                    auth.audit(user, "auth.password", "")
                except ValueError as exc:
                    self._fail(str(exc), 400)
                return
            if path == "/api/update/download":
                if auth.auth_required() and not user:
                    self._fail("请先登录", 401)
                    return
                try:
                    self._ok(updater.download(str(body.get("url") or ""),
                                              str(body.get("sha256") or ""),
                                              str(body.get("version") or "")))
                except ValueError as exc:
                    self._fail(str(exc), 400)
                return
            if path == "/api/update/apply":
                if auth.auth_required() and (not user or user.get("role") not in ("owner", "admin")):
                    self._fail("需要管理员权限", 403)
                    return
                try:
                    self._ok(updater.apply(str(body.get("path") or "")))
                except ValueError as exc:
                    self._fail(str(exc), 400)
                return
            if path == "/api/diagnostics":
                if auth.auth_required() and (not user or auth.role_level(user.get("role")) < 30):
                    self._fail("需要管理员登录", 401)
                    return
                st = license_mod.status()
                summary = engine.summary()
                pack = diagnostics.collect({
                    "version": version.current(),
                    "license": {"plan": st.get("plan"), "active": st.get("active"),
                                "expires": st.get("expires"), "days_left": st.get("days_left")},
                    "counts": {"shops": len(engine.load_shop_library()),
                               "products": len(engine.load_product_library()),
                               "orders": summary.get("orders", 0),
                               "aftersales": summary.get("aftersales", 0),
                               "users": len(auth.list_users())},
                    "auth_required": auth.auth_required(),
                })
                if user:
                    auth.audit(user, "diagnostics", pack.get("name", ""))
                self._ok(pack)
                return
            if path == "/api/users":
                if not user or auth.role_level(user.get("role")) < 30:
                    self._fail("需要管理员登录", 401)
                    return
                action = str(body.get("action") or "list")
                try:
                    if action == "create":
                        result = auth.create_user(body.get("username"), body.get("password"),
                                                  body.get("name"), body.get("role") or "operator")
                    elif action == "update":
                        result = auth.update_user(str(body.get("id") or ""), body)
                    elif action == "delete":
                        result = auth.delete_user(str(body.get("id") or ""), user.get("id"))
                    else:
                        result = auth.list_users()
                    auth.audit(user, "user." + action, body.get("username") or body.get("id") or "")
                    self._ok(result)
                except ValueError as exc:
                    self._fail(str(exc), 400)
                return
            if path == "/api/auth/settings":
                if not user or user.get("role") != "owner":
                    self._fail("只有老板可以修改登录策略", 403)
                    return
                auth.set_required(bool(body.get("auth_required")))
                auth.audit(user, "auth.settings", "required=%s" % bool(body.get("auth_required")))
                self._ok({"auth_required": auth.auth_required()})
                return
            if auth.auth_required() and path != "/api/license/activate":
                if not user:
                    self._fail("请先登录", 401)
                    return
                if user.get("role") == "viewer":
                    self._fail("只读账号不能执行写操作", 403)
                    return
            if path == "/api/inventory/adjust":
                try:
                    res = inventory.adjust(str(body.get("id") or ""),
                                           int(body.get("delta") or 0),
                                           str(body.get("reason") or ""), user)
                    if user:
                        auth.audit(user, "inventory.adjust",
                                   "%s %+d" % (body.get("id"), int(body.get("delta") or 0)))
                    self._ok(res)
                except (ValueError, TypeError) as exc:
                    self._fail(str(exc), 400)
                return
            if path == "/api/marketing":
                try:
                    action = str(body.get("action") or "add")
                    if action == "delete":
                        res = marketing.delete(str(body.get("id") or ""))
                    else:
                        res = marketing.add(body, user)
                    if user:
                        auth.audit(user, "marketing." + action, str(res.get("id") or res.get("deleted") or ""))
                    self._ok(res)
                except (ValueError, TypeError) as exc:
                    self._fail(str(exc), 400)
                return
            if path == "/api/tickets":
                try:
                    res = tickets.upsert(str(body.get("key") or ""),
                                         str(body.get("status") or ""),
                                         str(body.get("assignee") or ""),
                                         str(body.get("note") or ""), user)
                    if user:
                        auth.audit(user, "ticket.update", res.get("key", "")[:60])
                    self._ok(res)
                except ValueError as exc:
                    self._fail(str(exc), 400)
                return
            if path == "/api/suppliers":
                try:
                    action = str(body.get("action") or "save")
                    if action == "delete":
                        res = purchasing.delete_supplier(str(body.get("id") or ""))
                    else:
                        res = purchasing.save_supplier(body)
                    if user:
                        auth.audit(user, "supplier." + action, res.get("name") or res.get("deleted") or "")
                    self._ok(res)
                except ValueError as exc:
                    self._fail(str(exc), 400)
                return
            if path == "/api/purchases":
                try:
                    action = str(body.get("action") or "create")
                    if action == "status":
                        res = purchasing.set_status(str(body.get("id") or ""),
                                                    str(body.get("status") or ""),
                                                    str(body.get("tracking") or ""), user)
                    elif action == "delete":
                        res = purchasing.delete_purchase(str(body.get("id") or ""))
                    else:
                        res = purchasing.create_purchase(body, user)
                    if user:
                        auth.audit(user, "purchase." + action, res.get("no") or res.get("deleted") or "")
                    self._ok(res)
                except (ValueError, TypeError) as exc:
                    self._fail(str(exc), 400)
                return
            if path == "/api/mysql/sync":
                try:
                    res = mysql_store.push_all()
                    if user:
                        auth.audit(user, "mysql.sync", str(res.get("counts", {})))
                    self._ok(res)
                except Exception as exc:  # noqa: BLE001
                    self._fail("MySQL 同步失败：" + str(exc)[:300], 400)
                return
            if path == "/api/mysql/config":
                cfg_file = os.path.join(ROOT, "data", "mysql.json")
                old = {}
                try:
                    if os.path.exists(cfg_file):
                        with open(cfg_file, encoding="utf-8") as f:
                            old = json.load(f)
                except Exception:  # noqa: BLE001
                    old = {}
                for k in ("host", "port", "user", "database", "charset"):
                    if body.get(k) not in (None, ""):
                        old[k] = body[k]
                if body.get("password"):
                    old["password"] = body["password"]
                with open(cfg_file, "w", encoding="utf-8") as f:
                    json.dump(old, f, ensure_ascii=False, indent=2)
                safe = {k: v for k, v in old.items() if k != "password"}
                safe["password_set"] = bool(old.get("password"))
                self._ok({"saved": True, "config": safe})
                return
            if path == "/api/backup":
                self._ok(store.backup())
                return
            if path == "/api/backup/restore":
                try:
                    self._ok(store.restore_backup(str(body.get("name") or "")))
                except ValueError as exc:
                    self._fail(str(exc), 400)
                return
            if path != "/api/license/activate":
                lic = license_mod.status()
                if not lic.get("active"):
                    self._fail("试用或授权已到期，请到「授权」页激活后继续写操作", 402)
                    return
            if path == "/api/accounts":
                acc = engine.save_account(body)
                self._ok(acc)
            elif path == "/api/accounts/delete":
                engine.delete_account(str(body.get("id") or ""))
                self._ok({})
            elif path == "/api/sync":
                acc_id = body.get("account_id") or None
                results = engine.sync_all(acc_id)
                self._ok(results)
            elif path == "/api/settings":
                minutes = engine.set_auto_sync(body.get("auto_sync_minutes"))
                self._ok({"auto_sync_minutes": minutes})
            elif path == "/api/clear":
                engine.clear_data(str(body.get("kind") or "all"))
                self._ok({})
            elif path == "/api/import/preview":
                self._ok(engine.import_preview(
                    str(body.get("filename") or ""),
                    str(body.get("content_b64") or ""),
                    str(body.get("kind") or ""),
                ))
            elif path == "/api/import/commit":
                self._ok(engine.import_commit(
                    str(body.get("filename") or ""),
                    str(body.get("content_b64") or ""),
                    str(body.get("kind") or ""),
                    body.get("account_id") or None,
                    str(body.get("account_name") or ""),
                    str(body.get("platform") or "pdd"),
                    str(body.get("local_shop_id") or ""),
                    bool(body.get("split_by_shop")),
                    body.get("shop_map") or {},
                ))
            elif path == "/api/shops":
                shop = body.get("shop") if isinstance(body.get("shop"), dict) else body
                name = str(shop.get("name") or "").strip()
                if not name:
                    self._fail("店铺名称不能为空", 400)
                    return
                platform = str(shop.get("platform") or "pdd").strip() or "pdd"
                shops = engine.load_shop_library()
                idx = None
                for i, s in enumerate(shops):
                    if (shop.get("id") and s.get("id") == shop.get("id")) or s.get("name") == name:
                        idx = i
                        break
                record = {
                    "id": shop.get("id") or ("shop-" + str(int(time.time()))),
                    "name": name,
                    "platform": platform,
                    "status": str(shop.get("status") or "正常"),
                    "sales30d": float(shop.get("sales30d") or 0),
                    "orders30d": int(shop.get("orders30d") or 0),
                    "pendingShip": int(shop.get("pendingShip") or 0),
                    "afterSale": int(shop.get("afterSale") or 0),
                    "rating": float(shop.get("rating") or 0),
                    "target30d": float(shop.get("target30d") or 0),
                    "expireAt": str(shop.get("expireAt") or ""),
                    "note": str(shop.get("note") or ""),
                    "createdAt": str(shop.get("createdAt") or time.strftime("%Y-%m-%d")),
                }
                if idx is None:
                    shops.append(record)
                else:
                    record["id"] = shops[idx].get("id") or record["id"]
                    shops[idx] = record
                engine.save_shop_library(shops)
                self._ok(record)
            elif path == "/api/license/activate":
                try:
                    self._ok(license_mod.activate(str(body.get("key") or "")))
                except ValueError as exc:
                    self._fail(str(exc), 400)
            elif path == "/api/integrations/action":
                action = str(body.get("action") or "")
                if action == "qr_login":
                    self._ok(integrations.start_qr_login(body.get("timeout") or 180))
                elif action == "sync_orders":
                    self._ok(integrations.start_order_sync())
                elif action == "wechat_send":
                    self._ok(integrations.send_wechat(str(body.get("text") or "")))
                else:
                    self._fail("未知操作", 400)
            else:
                self._fail("接口不存在", 404)
        except ApiError as e:
            self._fail(str(e), 400)
        except engine.SyncError as e:
            self._fail(str(e), 400)
        except Exception as e:  # noqa: BLE001
            diagnostics.log_error("%s %s" % (self.command, path))
            self._fail("服务异常：%s" % e, 500)

    # 兼容直接用 /api/accounts/xxx 删除？（不用，统一 POST）


def scheduler():
    while True:
        try:
            cfg = engine.load_config()
            minutes = int(cfg.get("auto_sync_minutes") or 0)
            if minutes > 0:
                now = time.time()
                for acc in list(cfg.get("accounts") or []):
                    if not acc.get("enabled", True) or acc.get("import_only"):
                        continue
                    last = acc.get("last_sync") or ""
                    try:
                        last_ts = time.mktime(time.strptime(last, "%Y-%m-%d %H:%M:%S")) if last else 0
                    except ValueError:
                        last_ts = 0
                    if now - last_ts >= minutes * 60:
                        engine.sync_account(acc["id"])
            try:
                store.daily_backup()
            except Exception:
                pass
        except Exception:
            pass
        time.sleep(30)


def create_server(port=PORT):
    socketserver.ThreadingTCPServer.allow_reuse_address = True
    httpd = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    httpd.daemon_threads = True
    return httpd


def main():
    try:
        httpd = create_server()
    except OSError:
        print("端口 %d 已被占用，可能看板已经在运行。" % PORT)
        webbrowser.open("http://127.0.0.1:%d/" % PORT)
        return
    engine.ensure_demo()
    threading.Thread(target=scheduler, daemon=True).start()
    print("店脉 ShopPulse 已启动：http://127.0.0.1:%d/" % PORT)
    print("同步数据目录：%s" % engine.DATA_DIR)
    print("关闭此窗口即停止服务（浏览器与 data/ 里的数据不会丢）。")
    if "--no-browser" not in sys.argv:
        threading.Timer(0.8, lambda: webbrowser.open("http://127.0.0.1:%d/" % PORT)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()
