"""端口护栏。一期只记 alert，不投递 enforce。"""

BLOCKABLE = frozenset({"user"})


def may_block(role: str) -> bool:
    return role == "user"


def chosen_action(role: str, policy_action: str | None, *, suspect_cascade: bool, mac_flap: bool, suppressed: bool) -> str:
    """策略想做什么。非 user、级联、漂移、抑制都退回 alert。没有策略也是 alert。"""
    action = policy_action or "alert"
    if action == "alert":
        return "alert"
    if not may_block(role) or suspect_cascade or mac_flap or suppressed:
        return "alert"
    return action


def phase1_enforce_jobs() -> list:
    """一期不投递阻断。设备命令留到样本通过之后。"""
    return []
