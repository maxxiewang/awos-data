"""Fixed AWOS collection scope, independent of airport list order."""
AIRPORTS = (
    "ZSPD",  # 上海浦东
    "ZSQD",  # 青岛胶东
    "ZBAA",  # 北京首都
    "ZGGG",  # 广州白云
    "ZGSZ",  # 深圳宝安
    "ZHHH",  # 武汉天河
    "ZUCK",  # 重庆江北
    "ZUUU",  # 成都双流
)


# Temporary scope for Guangzhou only. Preserve all original clipboard metadata.
RUNWAY_LIMITS = {"ZGGG": ("02L/20R", "02R/20L")}


def require_eight(config):
    routes = config.get("airports", {})
    if set(routes) != set(AIRPORTS):
        raise ValueError("当前配置与固定八城不一致，请先运行 ./verify-airports.sh")
    config["airports"] = {code: routes[code] for code in AIRPORTS}
