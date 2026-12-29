"""Fixed AWOS collection scope, independent of airport list order."""
AIRPORTS = (
    "ZBAA",  # 北京首都
    "ZUUU",  # 成都双流
    "ZUCK",  # 重庆江北
    "ZSPD",  # 上海浦东
    "ZGSZ",  # 深圳宝安
    "ZGGG",  # 广州白云
    "ZHHH",  # 武汉天河
    "ZSQD",  # 青岛胶东
)


def require_eight(config):
    routes = config.get("airports", {})
    if set(routes) != set(AIRPORTS):
        raise ValueError("当前配置与固定八城不一致，请先运行 ./verify-airports.sh")
    config["airports"] = {code: routes[code] for code in AIRPORTS}
