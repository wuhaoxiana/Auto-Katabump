#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import os
import time
import json
import subprocess
import requests
from seleniumbase import SB

# Telegram 配置
TG_CHAT_ID   = os.environ.get("TG_CHAT_ID") or ""        # tg通知 chat id(可选)
TG_BOT_TOKEN = os.environ.get("TG_BOT_TOKEN") or ""      # tg通知bot token(可选)

BASE_URL = "https://dashboard.katabump.com"  # 网站链接

# 账号之间的间隔秒数（降低频繁登录触发风控的概率）
ACCOUNT_DELAY = max(0, int(os.environ.get("ACCOUNT_DELAY", "3") or "3"))

# 当前账号截图文件名前缀，避免多账号互相覆盖
SHOT_PREFIX = ""


def _save_shot(sb, name: str):
    try:
        sb.save_screenshot(f"{SHOT_PREFIX}{name}")
    except Exception as e:
        print(f"⚠️ 截图保存失败: {e}")


def _mask_email(email: str) -> str:
    """邮箱脱敏：保留用户名前2位和后2位，中间用****代替"""
    email = email or ""
    if '@' in email:
        name, domain = email.split('@', 1)
        if len(name) > 4:
            return f"{name[:2]}****{name[-2:]}@{domain}"
        return f"{name}@{domain}"
    return email[:2] + '****'


# ===== 多账号配置解析 =====

def _parse_accounts_blob(text: str):
    """解析 KATABUMP_ACCOUNTS，支持 JSON 数组或逐行 email,password / email:password"""
    accounts = []
    text = (text or "").strip()
    if not text:
        return accounts

    # 优先按 JSON 数组解析（密码含逗号/冒号时推荐）
    if text.startswith("["):
        try:
            data = json.loads(text)
            if not isinstance(data, list):
                raise ValueError("顶层不是数组")
            for item in data:
                if isinstance(item, dict):
                    email = str(item.get("email") or item.get("KATABUMP_EMAIL") or "").strip()
                    password = str(item.get("password") or item.get("KATABUMP_PASSWORD") or "").strip()
                    if email and password:
                        accounts.append((email, password))
                elif isinstance(item, (list, tuple)) and len(item) >= 2:
                    email, password = str(item[0]).strip(), str(item[1]).strip()
                    if email and password:
                        accounts.append((email, password))
            return accounts
        except Exception as e:
            print(f"⚠️ KATABUMP_ACCOUNTS JSON 解析失败，改用逐行解析: {e}")

    # 逐行解析：email,password 或 email:password
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        sep = "," if "," in line else (":" if ":" in line else None)
        if sep is None:
            print("⚠️ 忽略格式错误的账号行（应为 email,password 或 email:password，内容已隐藏）")
            continue
        email, password = line.split(sep, 1)
        email, password = email.strip(), password.strip()
        if email and password:
            accounts.append((email, password))
        else:
            print("⚠️ 忽略邮箱或密码为空的账号行")
    return accounts


def load_accounts():
    """合并所有账号来源并按邮箱去重，返回 [{'email','password'}, ...]"""
    accounts = []
    seen = set()

    def add(email, password, source):
        email = (email or "").strip()
        password = (password or "").strip()
        if not email or not password:
            return
        key = email.lower()
        if key in seen:
            print(f"ℹ️ 跳过重复账号: {_mask_email(email)} (来源: {source})")
            return
        seen.add(key)
        accounts.append({"email": email, "password": password})
        print(f"✅ 已加载账号: {_mask_email(email)} (来源: {source})")

    # 1. 推荐：单个 Secret 存多个账号
    for email, password in _parse_accounts_blob(os.environ.get("KATABUMP_ACCOUNTS")):
        add(email, password, "KATABUMP_ACCOUNTS")

    # 2. 可选：编号 Secrets，KATABUMP_EMAIL_1 / KATABUMP_PASSWORD_1 ...
    for i in range(1, 21):
        add(os.environ.get(f"KATABUMP_EMAIL_{i}"), os.environ.get(f"KATABUMP_PASSWORD_{i}"),
            f"KATABUMP_EMAIL_{i}")

    # 3. 兼容旧版单账号 Secrets
    add(os.environ.get("KATABUMP_EMAIL"), os.environ.get("KATABUMP_PASSWORD"), "KATABUMP_EMAIL")

    return accounts


def parse_account_selector(selector: str):
    """解析手动触发时的账号序号，如 '1,3'、'2-4'、'1,3-5'；留空返回 None（全部）"""
    selector = (selector or "").strip().replace("，", ",").replace("～", "-")
    if not selector:
        return None
    indices = set()
    for part in selector.split(","):
        part = part.strip()
        if not part:
            continue
        sep = "-" if "-" in part else ("–" if "–" in part else None)
        if sep:
            a, b = part.split(sep, 1)
            try:
                start, end = int(a.strip()), int(b.strip())
            except ValueError:
                print(f"⚠️ 忽略无法解析的账号范围: {part}")
                continue
            if start > end:
                start, end = end, start
            indices.update(range(start, end + 1))
        else:
            try:
                indices.add(int(part))
            except ValueError:
                print(f"⚠️ 忽略无法解析的账号序号: {part}")
    return indices or None


def select_accounts(accounts, selector):
    """按 1-based 行号筛选账号，selector 为空时返回全部"""
    indices = parse_account_selector(selector)
    if indices is None:
        return accounts
    selected = [acc for i, acc in enumerate(accounts, 1) if i in indices]
    invalid = sorted(indices - set(range(1, len(accounts) + 1)))
    if invalid:
        print(f"⚠️ 以下账号行号不存在，已忽略: {invalid}")
    print(f"🎯 按序号 '{selector}' 选中 {len(selected)}/{len(accounts)} 个账号")
    return selected


#  Telegram 推送模块
def send_tg_text(text: str):
    """发送纯文本 Telegram 通知"""
    if not TG_BOT_TOKEN or not TG_CHAT_ID:
        print("ℹ️ 未配置 TG_BOT_TOKEN 或 TG_CHAT_ID，跳过 Telegram 推送。")
        return

    url = f"https://api.telegram.org/bot{TG_BOT_TOKEN}/sendMessage"
    payload = {
        "chat_id": TG_CHAT_ID,
        "text": text
    }

    try:
        r = requests.post(url, json=payload, timeout=10)
        if r.status_code == 200:
            print("📩 Telegram 通知发送成功！")
        else:
            print(f"⚠️ Telegram 通知发送失败: {r.text}")
    except Exception as e:
        print(f"⚠️ Telegram 通知发送异常: {e}")


def send_tg_message(status_icon, status_text, email="", prefix="", detail=""):
    """发送单账号续期通知"""
    local_time = time.gmtime(time.time() + 8 * 3600)  # 北京时间 (UTC+8)
    current_time_str = time.strftime("%Y-%m-%d %H:%M:%S", local_time)

    lines = [
        "🇫🇷 katabump 续期通知",
        "",
        f"{status_icon} {status_text}",
    ]
    if email:
        lines.append(f"👤 续期账户: {prefix}{_mask_email(email)}")
    if detail:
        lines.append(f"📝 详情: {detail}")
    lines.append(f"⏱️ 续期时间: {current_time_str}")

    send_tg_text("\n".join(lines))


def send_summary(results, total):
    """发送全部账号的汇总通知"""
    ok = sum(1 for r in results if r["status"] == "success")
    not_ready = sum(1 for r in results if r["status"] == "not_ready")
    failed = total - ok - not_ready

    lines = [
        f"📊 katabump 多账号续期汇总（共 {total} 个账号）",
        "",
        f"✅ 续期成功: {ok}",
        f"⏳ 未到续期时间: {not_ready}",
        f"❌ 失败 / 异常: {failed}",
        "",
    ]
    icon_map = {"success": "✅", "not_ready": "⏳", "unknown": "ℹ️", "failed": "❌"}
    for r in results:
        label = r.get("label") or f"{r.get('index', '?')}/{total}"
        lines.append(f"{icon_map.get(r['status'], '❌')} [{label}] "
                     f"{_mask_email(r['email'])}: {r['detail']}")

    send_tg_text("\n".join(lines))


#  页面注入脚本
_EXPAND_JS = """
(function() {
    var ts = document.querySelector('input[name="cf-turnstile-response"]');
    if (!ts) return 'no-turnstile';
    var el = ts;
    for (var i = 0; i < 20; i++) {
        el = el.parentElement;
        if (!el) break;
        var s = window.getComputedStyle(el);
        if (s.overflow === 'hidden' || s.overflowX === 'hidden' || s.overflowY === 'hidden')
            el.style.overflow = 'visible';
        el.style.minWidth = 'max-content';
    }
    document.querySelectorAll('iframe').forEach(function(f){
        if (f.src && f.src.includes('challenges.cloudflare.com')) {
            f.style.width = '300px'; f.style.height = '65px';
            f.style.minWidth = '300px';
            f.style.visibility = 'visible'; f.style.opacity = '1';
        }
    });
    return 'done';
})()
"""

_EXISTS_JS = """
(function(){
    return document.querySelector('input[name="cf-turnstile-response"]') !== null;
})()
"""

_SOLVED_JS = """
(function(){
    var i = document.querySelector('input[name="cf-turnstile-response"]');
    return !!(i && i.value && i.value.length > 20);
})()
"""

_WININFO_JS = """
(function(){
    return {
        sx: window.screenX || 0,
        sy: window.screenY || 0,
        oh: window.outerHeight,
        ih: window.innerHeight
    };
})()
"""

# ===== 自动续期相关 =====

# 在模态框内查找 iframe 并展开，返回点击坐标
_ALTCHA_EXPAND_JS = """
(function() {
    var modal = document.querySelector('div.modal.show') || document;
    var iframes = modal.querySelectorAll('iframe');
    for (var i = 0; i < iframes.length; i++) {
        var r = iframes[i].getBoundingClientRect();
        if (r.width > 0 && r.height > 0) {
            iframes[i].style.width  = '300px';
            iframes[i].style.height = '150px';
            iframes[i].style.minWidth  = '300px';
            iframes[i].style.minHeight = '150px';
            iframes[i].style.visibility = 'visible';
            iframes[i].style.opacity = '1';
            var el = iframes[i];
            for (var j = 0; j < 10; j++) {
                el = el.parentElement;
                if (!el) break;
                el.style.overflow = 'visible';
            }
            var r2 = iframes[i].getBoundingClientRect();
            return { cx: Math.round(r2.x + 30), cy: Math.round(r2.y + r2.height / 2) };
        }
    }
    return null;
})()
"""

# 检测 ALTCHA 是否已验证通过
_ALTCHA_SOLVED_JS = """
(function(){
    var modal = document.querySelector('div.modal.show') || document;
    // hidden input 有值
    var inputs = modal.querySelectorAll('input[type="hidden"]');
    for (var i = 0; i < inputs.length; i++) {
        var n = (inputs[i].name || '').toLowerCase();
        if ((n.includes('altcha') || n.includes('captcha')) &&
            inputs[i].value && inputs[i].value.length > 20) return true;
    }
    // checkbox 变为 disabled
    var cbs = modal.querySelectorAll('input[type="checkbox"]');
    for (var j = 0; j < cbs.length; j++) {
        if (cbs[j].disabled) return true;
    }
    // widget data-state 属性
    var w = modal.querySelector('[data-state="verified"],.altcha--verified,.altcha-verified');
    if (w) return true;
    return false;
})()
"""

#  底层输入工具
def js_fill_input(sb, selector: str, text: str):
    safe_text = text.replace('\\', '\\\\').replace('"', '\\"')
    sb.execute_script(f"""
    (function(){{
        var el = document.querySelector('{selector}');
        if (!el) return;
        var nativeInputValueSetter = Object.getOwnPropertyDescriptor(window.HTMLInputElement.prototype, "value").set;
        if (nativeInputValueSetter) {{
            nativeInputValueSetter.call(el, "{safe_text}");
        }} else {{
            el.value = "{safe_text}";
        }}
        el.dispatchEvent(new Event('input', {{ bubbles: true }}));
        el.dispatchEvent(new Event('change', {{ bubbles: true }}));
    }})()
    """)

def _activate_window():
    for cls in ["chrome", "chromium", "Chromium", "Chrome", "google-chrome"]:
        try:
            r = subprocess.run(["xdotool", "search", "--onlyvisible", "--class", cls], capture_output=True, text=True, timeout=3)
            wids = [w for w in r.stdout.strip().split("\n") if w.strip()]
            if wids:
                subprocess.run(["xdotool", "windowactivate", "--sync", wids[0]], timeout=3, stderr=subprocess.DEVNULL)
                time.sleep(0.2)
                return
        except Exception:
            pass
    try:
        subprocess.run(["xdotool", "getactivewindow", "windowactivate"], timeout=3, stderr=subprocess.DEVNULL)
    except Exception:
        pass

#  人机验证处理（使用 SeleniumBase 内置 uc_gui_click_captcha）
def handle_turnstile(sb) -> bool:
    print("🔍 处理 Cloudflare Turnstile 验证...")
    time.sleep(2)

    # 检查是否已静默通过
    if sb.execute_script(_SOLVED_JS):
        print("✅ 已静默通过")
        return True

    # 尝试展开 Turnstile（防止被父容器 overflow:hidden 裁剪）
    for _ in range(3):
        try: sb.execute_script(_EXPAND_JS)
        except Exception: pass
        time.sleep(0.5)

    # 使用 SeleniumBase 内置 uc_gui_click_captcha 处理 Turnstile
    # 该方法自动完成：检测验证码类型 → 定位 iframe → 计算坐标 → PyAutoGUI 平滑点击
    for attempt in range(6):
        if sb.execute_script(_SOLVED_JS):
            print(f"✅ Turnstile 通过（第 {attempt} 次尝试）")
            return True

        print(f"🖱️ 第 {attempt + 1} 次调用 uc_gui_click_captcha...")
        try:
            sb.uc_gui_click_captcha()
        except Exception as e:
            print(f"⚠️ uc_gui_click_captcha 调用异常: {e}")

        # 等待验证结果（最多 8 秒）
        for _ in range(16):
            time.sleep(0.5)
            if sb.execute_script(_SOLVED_JS):
                print(f"✅ Turnstile 通过（第 {attempt + 1} 次尝试）")
                return True

        print(f"⚠️ 第 {attempt + 1} 次未通过，重试...")

    print("  ❌ Turnstile 6 次均失败")
    return False

#  账户登录
def login(sb, account) -> bool:
    email = account["email"]
    password = account["password"]
    print(f"🌐 打开登录页面: {BASE_URL}/auth/login")
    sb.uc_open_with_reconnect(BASE_URL + "/auth/login", reconnect_time=8)
    time.sleep(8)

    # 先等待 Cloudflare 验证通过（最多等 30 秒）
    print("⏳ 等待 Cloudflare 验证通过...")
    cf_passed = False
    for i in range(30):
        page_src = sb.get_page_source() or ""
        if 'input[name="email"]' in page_src.lower() or 'name="email"' in page_src.lower():
            cf_passed = True
            print(f"✅ Cloudflare 验证已通过（{i+1}s）")
            break
        time.sleep(1)
    if not cf_passed:
        print("⚠️ Cloudflare 验证可能未通过，继续尝试...")

    try:
        sb.wait_for_element('input[type="email"]', timeout=15)
    except Exception:
        # 尝试大写选择器作为后备
        try:
            sb.wait_for_element('input[type="Email"]', timeout=5)
        except Exception:
            print("❌ 页面未加载出登录表单")
            cur_url = sb.get_current_url()
            page_title = sb.get_title() or ""
            print(f"  当前 URL: {cur_url}")
            print(f"  当前标题: {page_title}")
            _save_shot(sb, "login_load_fail.png")
            return False

    print("🍪 关闭可能的 Cookie 弹窗...")
    try:
        for btn in sb.find_elements("button"):
            if "Accept" in (btn.text or ""):
                btn.click()
                time.sleep(0.5)
                break
    except Exception:
        pass

    print(f"📧 填写邮箱...")
    js_fill_input(sb, 'input[type="email"]', email)
    time.sleep(1)

    print("🔑 填写密码...")
    js_fill_input(sb, 'input[type="password"]', password)
    time.sleep(3)

    # 等待 Turnstile 验证框出现（最多 10 秒）
    print("⏳ 等待 Turnstile 验证框出现...")
    ts_found = False
    for i in range(10):
        if sb.execute_script(_EXISTS_JS):
            ts_found = True
            print(f"✅ 检测到 Turnstile（{i+1}s）")
            break
        time.sleep(1)

    if ts_found:
        if not handle_turnstile(sb):
            print("❌ 登录界面的 Turnstile 验证失败")
            _save_shot(sb, "login_turnstile_fail.png")
            return False
    else:
        print("ℹ️ 未检测到 Turnstile")

    print("🖱️ 敲击回车提交表单...")
    sb.press_keys('input[name="password"]', '\n')

    print("⏳ 等待登录跳转...")
    for _ in range(12):
        time.sleep(1)
        cur_url = sb.get_current_url().split('?')[0].lower()
        page_title = sb.get_title() or ""
        if cur_url.startswith(f"{BASE_URL}/dashboard") or "Dashboard | KataBump" in page_title.lower():
            break

    cur_url = sb.get_current_url().split('?')[0].lower()
    page_title = sb.get_title() or ""
    if cur_url.startswith(f"{BASE_URL}/dashboard") or "Dashboard | KataBump" in page_title.lower():
        print(f"✅ 登录成功！(URL: {sb.get_current_url()}, Title: {page_title})")
        return True

    print(f"❌ 登录失败，页面未跳转到账户页。(URL: {sb.get_current_url()}, Title: {page_title})")
    _save_shot(sb, "login_failed.png")
    return False

# ===== 自动续期流程 =====

def _read_alert(sb):
    """读取页面第一个 Bootstrap alert 的文本，找不到返回空串"""
    try:
        el = sb.find_element("div.alert", timeout=4)
        return (el.text or "").strip()
    except Exception:
        return ""


def _goto_server_detail(sb, account, prefix="") -> str:
    """在 Dashboard 首页查找并点击 See 进入服务器详情页，返回 ok / not_ready / failed"""
    print("\n🖥️  正在进入服务器续期页...")
    time.sleep(5)

    # 检查页面顶部是否已有"还无法续期"全局提示
    alert_text = _read_alert(sb)
    if alert_text and "can't renew" in alert_text.lower():
        print(f"ℹ️  页面顶部提示: {alert_text}")
        send_tg_message("⏳", "未到续期时间", account["email"], prefix, alert_text)
        return "not_ready"

    # 多种选择器尝试查找 See 链接
    selectors = [
        'a[href*="/servers/edit?id="]',
        'td a[href*="/servers/edit"]',
        'table a[href*="/servers/edit"]',
        'table td a',
    ]

    see_link = None
    for sel in selectors:
        try:
            see_link = sb.find_element(sel, timeout=8)
            print(f"✅ 通过选择器找到链接: {sel}")
            break
        except Exception:
            continue

    # 选择器全部失败，尝试通过文本内容查找
    if see_link is None:
        print("⚠️ 选择器未命中，尝试文本匹配...")
        try:
            for a in sb.find_elements("a"):
                if (a.text or "").strip().lower() == "see":
                    see_link = a
                    print("✅ 通过文本 'See' 找到链接")
                    break
        except Exception:
            pass

    if see_link is None:
        # 打印调试信息帮助排查
        cur_url = sb.get_current_url()
        title = sb.get_title() or ""
        print(f"❌ 未找到 'See' 链接")
        print(f"当前 URL: {cur_url}")
        print(f"页面标题: {title}")
        try:
            links = sb.find_elements("a")
            print(f"     页面共 {len(links)} 个链接:")
            for a in links[:20]:
                href = a.get_attribute("href") or ""
                txt  = (a.text or "").strip()[:30]
                if href:
                    print(f"       - [{txt}] -> {href}")
        except Exception:
            pass
        _save_shot(sb, "servers_page_fail.png")
        return "failed"

    print("🖱️  点击 'See' 进入服务器详情页...")
    see_link.click()
    time.sleep(5)
    print(f"📄 当前页面: {sb.get_current_url()}")
    return "ok"


def _open_renew_modal(sb) -> bool:
    """滚动到 Renew 按钮并点击，打开模态框"""
    print("\n🔄 查找 Renew 按钮...")
    try:
        renew_btn = sb.find_element('button[data-bs-target="#renew-modal"]', timeout=10)
    except Exception:
        try:
            renew_btn = sb.find_element('button.btn.btn-outline-primary', timeout=5)
        except Exception:
            print("  ❌ 未找到 Renew 按钮")
            return False

    sb.execute_script("""
        (function(){
            var btn = document.querySelector('button[data-bs-target="#renew-modal"]')
                     || document.querySelector('button.btn.btn-outline-primary');
            if (btn) btn.scrollIntoView({behavior:'smooth',block:'center'});
        })()
    """)
    time.sleep(0.8)
    renew_btn.click()
    print("🖱️ 已点击 Renew 按钮，等待确认框...")
    time.sleep(3)

    try:
        sb.find_element('div.modal.show', timeout=5)
        print("✅ Renew 模态框已弹出")
        return True
    except Exception:
        print("⚠️ 模态框未弹出")
        return False


def _submit_renew(sb):
    """点击模态框内的 Renew 提交按钮"""
    print("🖱️  点击模态框中的 Renew 按钮...")
    try:
        submit = sb.find_element('div.modal-footer button.btn.btn-primary', timeout=10)
        submit.click()
    except Exception:
        sb.execute_script("""
            (function(){
                var m = document.querySelector('button.btn.btn-primary');
                if (!m) return;
                var bs = m.querySelectorAll('button');
                for (var i = 0; i < bs.length; i++)
                    if (/renew/i.test(bs[i].textContent)) bs[i].click();
            })()
        """)
    time.sleep(8)


def _check_renew_result(sb, account, prefix="") -> str:
    """读取页面 alert 提示，判断续期结果并推送 TG 通知"""
    print("\n📋 检查续期结果...")
    alert_text = _read_alert(sb)
    if not alert_text:
        time.sleep(3)
        alert_text = _read_alert(sb)

    if alert_text:
        print(f"📩 页面提示: {alert_text}")
        low = alert_text.lower()
        if "can't renew" in low or "unable" in low:
            send_tg_message("⏳", "未到续期时间", account["email"], prefix, alert_text)
            return "not_ready"
        elif any(kw in low for kw in ("renewed", "success", "extended")):
            send_tg_message("✅", "续期成功", account["email"], prefix, alert_text)
            return "success"
        else:
            send_tg_message("ℹ️", "续期操作已执行", account["email"], prefix, alert_text)
            return "unknown"
    else:
        print("ℹ️ 未检测到明确的提示框，可能续期操作未生效")
        send_tg_message("ℹ️", "续期操作已执行", account["email"], prefix, "未检测到明确提示")
        return "unknown"


def renew_server(sb, account, prefix="") -> str:
    """登录成功后调用：自动进入详情页 -> Renew -> 提交，返回状态"""
    print("\n" + "#" * 25)
    print("  开始自动续期流程")
    print("#" * 25)

    goto_status = _goto_server_detail(sb, account, prefix)
    if goto_status != "ok":
        return goto_status

    if not _open_renew_modal(sb):
        return "failed"

    _submit_renew(sb)
    return _check_renew_result(sb, account, prefix)


def process_account(account, idx, total, sb_kwargs, prefix=None):
    """处理单个账号：独立浏览器会话，异常隔离，返回 (status, detail)"""
    global SHOT_PREFIX
    SHOT_PREFIX = f"acc{account.get('no', idx)}_"
    email = account["email"]
    if prefix is None:
        prefix = f"[{idx}/{total}] "

    print(f"🚀 启动浏览器 (账号 {idx}/{total}: {_mask_email(email)})...")
    try:
        with SB(**sb_kwargs) as sb:
            try:
                sb.open("https://api.ip.sb/ip")
                print(f"📍 当前出口IP: {sb.get_text('body')}")
            except Exception:
                pass

            if not login(sb, account):
                send_tg_message("❌", "登录失败", email, prefix)
                return "failed", "登录失败"

            status = renew_server(sb, account, prefix)
    except Exception as e:
        print(f"❌ 账号处理异常 ({_mask_email(email)}): {e}")
        send_tg_message("❌", "执行异常", email, prefix, str(e))
        return "failed", f"执行异常: {e}"

    detail_map = {
        "success": "续期成功",
        "not_ready": "未到续期时间",
        "unknown": "续期操作已执行（结果未知）",
        "failed": "续期流程失败",
    }
    return status, detail_map.get(status, "未知状态")


#  脚本执行入口 (可选代理)
def main():
    print("#" * 25)
    print("   katabump 多账号自动登录续期")
    print("#" * 25)

    accounts = load_accounts()
    for i, acc in enumerate(accounts, 1):
        acc["no"] = i
    all_count = len(accounts)
    if all_count == 0:
        print("❌ 未加载任何账号，请检查 KATABUMP_ACCOUNTS / KATABUMP_EMAIL 等 Secrets 配置。")
        send_tg_text("❌ katabump 续期未执行：未配置任何账号")
        return

    selector = os.environ.get("ACCOUNT_SELECTOR") or ""
    accounts = select_accounts(accounts, selector)
    total = len(accounts)
    if total == 0:
        print("❌ 按账号序号筛选后没有可续期的账号，终止执行。")
        return

    print(f"👥 共加载 {all_count} 个账号，本次续期 {total} 个，开始依次执行")

    IS_PROXY = os.environ.get("IS_PROXY", "false").lower() == "true"
    proxy_str = os.environ.get("PROXY_SERVER", "").strip() or "http://127.0.0.1:1081"
    sb_kwargs = {"uc": True, "headless": False}

    if IS_PROXY:
        print(f"🔗 挂载代理: {proxy_str}")
        sb_kwargs["proxy"] = proxy_str
    else:
        print("🌐 未使用代理，直连访问")

    results = []
    filtered = bool(selector.strip())
    for idx, account in enumerate(accounts, 1):
        label = f"行号 {account['no']}" if filtered else f"{idx}/{total}"
        prefix = f"[{label}] "
        print("\n" + "=" * 60)
        print(f"👤 账号 {label}: {_mask_email(account['email'])}")
        print("=" * 60)

        status, detail = process_account(account, idx, total, sb_kwargs, prefix)
        results.append({"index": account["no"], "label": label, "email": account["email"],
                        "status": status, "detail": detail})

        if idx < total and ACCOUNT_DELAY > 0:
            print(f"⏸️ 等待 {ACCOUNT_DELAY} 秒后处理下一个账号...")
            time.sleep(ACCOUNT_DELAY)

    print("\n" + "#" * 25)
    print("   全部账号处理完成")
    print("#" * 25)
    send_summary(results, total)


if __name__ == "__main__":
    main()
