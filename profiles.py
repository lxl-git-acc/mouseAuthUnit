"""Local macro profiles, key assignments and backward-compatible settings."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from hotkeys import normalize_hotkey
from macro_core import Action, parse_sequence


CONFIG_VERSION = 4
THEMES = ("system", "light", "dark")
MODES = {"once": "单次执行", "repeat": "按住执行", "hold": "按住映射", "toggle": "开关循环"}


@dataclass
class Profile:
    name: str
    hotkey: str = ""
    interval_ms: int = 200
    sequence: str = "mouse:left"
    mode: str = "toggle"


@dataclass
class Settings:
    profiles: list[Profile]
    active_profile: str
    panic_key: str = "Pause"
    current_key: str = ""
    float_key: str = "Ctrl+Alt+M"
    exclusive: bool = True
    click_toggle: bool = False
    theme: str = "system"
    load_warning: str = field(default="", compare=False, repr=False)
    ball_size: int = 68
    ball_opacity: int = 100
    ball_locked: bool = False
    ball_passthrough: bool = False
    ball_minimal: bool = False
    sound: bool = False


def default_settings() -> Settings:
    profile = Profile("默认配置", "Ctrl+Alt+1")
    return Settings([profile], profile.name)


def config_path() -> Path:
    base = os.environ.get("APPDATA") or Path.home() / ".config"
    return Path(base) / "MouseMacroTool" / "config.json"


def _key_slots(settings: Settings):
    # Resolve the emergency key first. It must remain usable during recovery.
    yield "panic", "紧急停止", settings, "panic_key"
    yield "current", "当前配置启停", settings, "current_key"
    yield "float", "悬浮球", settings, "float_key"
    for profile in settings.profiles:
        yield "profile:" + profile.name, f"配置“{profile.name}”", profile, "hotkey"


def _resolve_keys(settings: Settings, warnings: list[str] | None = None) -> dict[str, str]:
    """Only file loading may repair a binding, and every repair is reported."""
    owners: dict[str, str] = {}
    result: dict[str, str] = {}
    for role, label, owner, attr in _key_slots(settings):
        raw = getattr(owner, attr)
        try:
            if not isinstance(raw, str):
                raise ValueError("热键格式无效")
            key = normalize_hotkey(raw)
            if role == "panic" and not key:
                raise ValueError("不能为空")
            if key in owners:
                raise ValueError(f"{key} 已分配给{owners[key]}")
            if role != "panic" and key.rsplit("+", 1)[-1] == result["panic"]:
                raise ValueError(f"{key} 与紧急停止键 {result['panic']} 冲突")
        except ValueError as exc:
            if warnings is None:
                raise ValueError(f"{label}：{exc}") from exc
            key = "Pause" if role == "panic" else ""
            fix = "已恢复 Pause" if key else "已解除此绑定"
            warnings.append(f"{label}：{exc}，{fix}。")
        if warnings is not None:
            setattr(owner, attr, key)
        if key:
            result[role] = key
            owners[key] = label
    return result


def bindings(settings: Settings) -> dict[str, str]:
    names = set()
    if not settings.profiles:
        raise ValueError("至少需要保留一组配置。")
    for profile in settings.profiles:
        name = profile.name.strip()
        if not name or name != profile.name or name in names:
            raise ValueError("配置名称不能重复、为空或包含首尾空格。")
        names.add(name)
    return _resolve_keys(settings)


def validate_bindings(settings: Settings) -> None:
    """Check assignments even if the user is midway through editing a macro."""
    bindings(settings)


def next_hotkey(settings: Settings) -> str:
    used = set(bindings(settings).values())
    choices = (f"Ctrl+Alt+{digit}" for digit in "1234567890")
    return next((key for key in choices if key not in used), "")


def _action_key(name: str) -> str:
    if name.endswith(("_l", "_r")):
        name = name[:-2]
    if name == "alt_gr":
        return "alt"
    return name.replace("_", "").lower()


def _check_actions(actions: list[Action], reserved: dict[str, list[tuple[set[str], str]]],
                   looping: bool) -> None:
    # Holds are never released within a loop. The second pass covers holds at
    # the end of a sequence affecting actions at the beginning of the next.
    held: set[str] = set()
    for _ in range(2 if looping else 1):
        for index, action in enumerate(actions, 1):
            if action.kind not in {"key", "hold"}:
                continue
            keys = {_action_key(part) for part in str(action.value).split("+")}
            for main in keys - held:
                for modifiers, hotkey in reserved.get(main, ()):
                    if modifiers <= keys | held:
                        raise ValueError(f"第 {index} 个动作与热键 {hotkey} 冲突。")
            if action.kind == "hold":
                held.update(keys)
        if not held:
            break


def _validate_preferences(settings: Settings) -> None:
    if settings.theme not in THEMES or not all(
        isinstance(flag, bool) for flag in (
            settings.exclusive, settings.click_toggle, settings.ball_locked,
            settings.ball_passthrough, settings.ball_minimal, settings.sound,
        )
    ):
        raise ValueError("配置中的界面主题或开关设置无效。")
    if type(settings.ball_size) is not int or not 36 <= settings.ball_size <= 96:
        raise ValueError("悬浮球大小应为 36 到 96 像素。")
    if type(settings.ball_opacity) is not int or not 30 <= settings.ball_opacity <= 100:
        raise ValueError("悬浮球不透明度应为 30% 到 100%。")
    if settings.ball_passthrough and not normalize_hotkey(settings.float_key):
        raise ValueError("开启鼠标穿透前，请设置收起或展开主窗口的热键。")


def validate(settings: Settings) -> dict[str, tuple[list[Action], int]]:
    reserved: dict[str, list[tuple[set[str], str]]] = {}
    bound = bindings(settings)
    for key in bound.values():
        *modifiers, main = key.lower().split("+")
        reserved.setdefault(main, []).append((set(modifiers), key))
    _validate_preferences(settings)
    validated = {}
    for profile in settings.profiles:
        try:
            if type(profile.interval_ms) is not int or not 0 <= profile.interval_ms <= 3_600_000:
                raise ValueError("动作间隔必须是 0 到 3600000 之间的整数（毫秒）。")
            if not isinstance(profile.mode, str) or profile.mode not in MODES:
                raise ValueError("执行模式无效。")
            actions = parse_sequence(profile.sequence)
            if profile.mode == "hold" and (len(actions) != 1 or actions[0].kind != "key"):
                raise ValueError("按住映射只填写一个按键或组合键，如 v 或 ctrl+v。")
            if profile.mode in ("repeat", "hold") and any(
                bound.get(role, "").split("+")[-1] == "Pause"
                for role in ("current", "profile:" + profile.name)
            ):
                raise ValueError("Pause 可能没有松开事件，请为按住模式更换热键。")
            _check_actions(actions, reserved, profile.mode in ("repeat", "toggle"))
        except ValueError as exc:
            raise ValueError(f"配置“{profile.name}”：{exc}") from exc
        validated[profile.name] = (actions, profile.interval_ms)
    if settings.active_profile not in validated:
        raise ValueError("当前选中的配置不存在。")
    return validated


def load_config(path: Path | None = None) -> Settings:
    """Migrate only in memory until an explicit save/start."""
    target = path or config_path()
    try:
        data = json.loads(target.read_text(encoding="utf-8-sig"))
    except FileNotFoundError:
        return default_settings()
    except (UnicodeError, json.JSONDecodeError) as exc:
        raise ValueError("配置文件无法解析，请检查 JSON 格式和编码。") from exc
    if not isinstance(data, dict):
        raise ValueError("配置文件格式无效。")
    version = data.get("version", 2 if "profiles" in data else 1)
    if type(version) is not int or version not in (1, 2, 3, CONFIG_VERSION):
        raise ValueError(f"不支持的配置文件版本：{version}。")
    rows = data.get("profiles")
    if version == 1 and "profiles" not in data and "sequence" in data:
        rows = [dict(data, name="默认配置", hotkey=data.get("hotkey", "F8"))]
    if not isinstance(rows, list) or not rows:
        raise ValueError("未找到有效的配置列表。")

    profiles: list[Profile] = []
    names: set[str] = set()
    warnings: list[str] = []
    for i, row in enumerate(rows, 1):
        if not isinstance(row, dict) or not isinstance(row.get("sequence"), str):
            raise ValueError(f"第 {i} 组配置缺少有效的动作序列。")
        raw = row.get("name")
        base = raw.strip() if isinstance(raw, str) else ""
        name = base = base or "配置"
        suffix = 2
        while name in names:
            name = f"{base} {suffix}"
            suffix += 1
        if name != raw:
            warnings.append(f"第 {i} 组配置已更名为“{name}”。")
        names.add(name)
        try:
            interval = int(str(row.get("interval_ms", 200)))
            if not 0 <= interval <= 3_600_000:
                raise ValueError
        except ValueError as exc:
            raise ValueError(f"配置“{name}”的动作间隔无效。") from exc
        mode = row.get("mode") if version >= 4 else "toggle"
        if not isinstance(mode, str) or mode not in MODES:
            raise ValueError(f"配置“{name}”的执行模式无效。")
        profiles.append(Profile(name, row.get("hotkey", ""), interval, row["sequence"], mode))

    active = data.get("active_profile")
    if not isinstance(active, str) or active not in names:
        active = profiles[0].name
    if version < 3:
        # Keep both F12 and the former pass-through behavior for existing users.
        settings = Settings(profiles, active, panic_key="F12", float_key="", exclusive=False)
    else:
        settings = Settings(profiles, active)
        for attr in ("panic_key", "current_key", "float_key", "exclusive", "click_toggle", "theme"):
            if attr in data:
                setattr(settings, attr, data[attr])
        if version >= 4:
            for attr in ("ball_size", "ball_opacity", "ball_locked", "ball_passthrough",
                         "ball_minimal", "sound"):
                if attr in data:
                    setattr(settings, attr, data[attr])
    _resolve_keys(settings, warnings)
    if settings.ball_passthrough is True and not settings.float_key:
        settings.ball_passthrough = False
        warnings.append("未绑定展开主窗口的热键，已关闭鼠标穿透。")
    _validate_preferences(settings)
    settings.load_warning = "\n".join(warnings)
    return settings


def _write_json(target: Path, data: dict) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=target.parent, suffix=".tmp", delete=False) as stream:
        temp = Path(stream.name)
    try:
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        temp.replace(target)
    finally:
        temp.unlink(missing_ok=True)


def save_config(settings: Settings, path: Path | None = None) -> dict[str, tuple[list[Action], int]]:
    validated = validate(settings)
    data = asdict(settings)
    data.pop("load_warning")
    data["version"] = CONFIG_VERSION
    _write_json(path or config_path(), data)
    return validated


def load_position() -> tuple[int, int] | None:
    try:
        data = json.loads(config_path().with_name("ui.json").read_text(encoding="utf-8"))
        if isinstance(data, dict) and all(
            type(data.get(k)) is int and -(2**31) <= data[k] < 2**31 for k in ("x", "y")
        ):
            return data["x"], data["y"]
    except (OSError, ValueError):
        pass
    return None


def save_position(x: int, y: int) -> None:
    _write_json(config_path().with_name("ui.json"), {"x": x, "y": y})
