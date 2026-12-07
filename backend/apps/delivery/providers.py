"""云厂商与操作系统预设：前端「添加服务器」的引导数据。

只放「不敏感、可公开」的信息：默认登录用户、常见地域、镜像建议、端口放行提示。
真实的地址与凭据由用户在页面填写，加密后落库，任何接口都不回显原文。
"""

PROVIDERS = [
    {
        "key": "tencent",
        "name": "腾讯云 CVM",
        "short": "腾讯云",
        "default_user": "root",
        "region_placeholder": "ap-guangzhou",
        "regions": [
            "ap-guangzhou",
            "ap-shanghai",
            "ap-beijing",
            "ap-chengdu",
            "ap-nanjing",
            "ap-hongkong",
        ],
        "os_hints": ["Ubuntu 22.04", "TencentOS Server", "CentOS 7.9"],
        "tips": [
            "在「安全组」放行 22/tcp（建议只放行你的办公出口 IP）",
            "Ubuntu 镜像默认用户通常是 ubuntu，其它镜像多为 root",
            "云硬盘挂载在 /www 时注意 fstab，重启后目录会消失",
        ],
        "checks": ["安全组 22 端口", "实例公网 IP", "密钥对或密码登录"],
    },
    {
        "key": "aliyun",
        "name": "阿里云 ECS",
        "short": "阿里云",
        "default_user": "root",
        "region_placeholder": "cn-hangzhou",
        "regions": ["cn-hangzhou", "cn-shanghai", "cn-beijing", "cn-shenzhen", "cn-chengdu"],
        "os_hints": ["Alibaba Cloud Linux 3", "Ubuntu 22.04", "CentOS 7.9"],
        "tips": [
            "在「安全组」放行 22/tcp；宝塔面板会额外占用 8888",
            "Alibaba Cloud Linux 用 dnf，安装命令与 CentOS 8 类似",
            "ECS 默认用户可能是 root，也可能是 ecs-user，以控制台为准",
        ],
        "checks": ["安全组 22 端口", "实例公网 IP", "密钥对"],
    },
    {
        "key": "huawei",
        "name": "华为云 ECS",
        "short": "华为云",
        "default_user": "root",
        "region_placeholder": "cn-north-4",
        "regions": ["cn-north-4", "cn-east-3", "cn-south-1", "cn-southwest-2"],
        "os_hints": ["Huawei Cloud EulerOS", "Ubuntu 22.04", "CentOS 7.9"],
        "tips": [
            "在「安全组」放行 22/tcp",
            "Huawei Cloud EulerOS 与 openEuler 同源，包管理用 dnf",
            "首次登录可能需要先重置密码",
        ],
        "checks": ["安全组 22 端口", "弹性公网 IP", "登录方式"],
    },
    {
        "key": "aws",
        "name": "Amazon EC2",
        "short": "AWS",
        "default_user": "ubuntu",
        "region_placeholder": "ap-southeast-1",
        "regions": ["ap-southeast-1", "ap-northeast-1", "us-east-1", "eu-west-1"],
        "os_hints": ["Ubuntu 22.04", "Amazon Linux 2023", "Debian 12"],
        "tips": [
            "Security Group 放行 22/tcp",
            "Ubuntu AMI 用 ubuntu，Amazon Linux 用 ec2-user，Debian 用 admin",
            "只支持密钥登录：把 .pem 内容粘贴到「私钥」",
            "国内访问海外地域可能很慢，构建建议放同地域",
        ],
        "checks": ["Security Group 22", "弹性 IP", "密钥对 .pem"],
    },
    {
        "key": "azure",
        "name": "Azure VM",
        "short": "Azure",
        "default_user": "azureuser",
        "region_placeholder": "eastasia",
        "regions": ["eastasia", "southeastasia", "chinaeast2", "japaneast"],
        "os_hints": ["Ubuntu 22.04", "Debian 12", "Rocky Linux 9"],
        "tips": [
            "在 NSG（网络安全组）放行 22/tcp",
            "创建 VM 时生成的自定义用户就是登录名，通常不是 root",
            "需要 sudo 时确认该用户在 sudo 组",
        ],
        "checks": ["NSG 22 端口", "公共 IP", "SSH 密钥"],
    },
    {
        "key": "gcp",
        "name": "Google Cloud CE",
        "short": "GCP",
        "default_user": "your-user",
        "region_placeholder": "asia-east1",
        "regions": ["asia-east1", "asia-southeast1", "us-central1", "europe-west1"],
        "os_hints": ["Ubuntu 22.04", "Debian 12", "Container-Optimized OS"],
        "tips": [
            "在 VPC 防火墙放行 22/tcp",
            "登录名是创建实例时填的用户名，元数据里的 SSH Key 决定权限",
            "Container-Optimized OS 不适合直接部署，请选 Ubuntu/Debian",
        ],
        "checks": ["防火墙 22 端口", "外部 IP", "元数据 SSH Key"],
    },
    {
        "key": "self_hosted",
        "name": "自建机房 / 物理机",
        "short": "自建",
        "default_user": "root",
        "region_placeholder": "idc-shanghai",
        "regions": [],
        "os_hints": ["Ubuntu 22.04", "Debian 12", "Rocky Linux 9", "openEuler"],
        "tips": [
            "确认公网可达，或在同一内网部署平台",
            "建议关闭密码登录，只用密钥 + 非 root 用户 + sudo",
            "检查防火墙：ufw / firewalld / iptables 三层都可能拦 22",
        ],
        "checks": ["公网/内网可达", "防火墙 22", "登录用户权限"],
    },
    {
        "key": "other",
        "name": "其他厂商",
        "short": "其他",
        "default_user": "root",
        "region_placeholder": "按实际填写",
        "regions": [],
        "os_hints": ["Ubuntu / Debian", "RHEL 系", "Alpine"],
        "tips": [
            "只要能被 SSH 访问，且有 systemd 或等价服务管理即可",
            "不清楚发行版时先点「测试连接」，平台会自动探测",
        ],
        "checks": ["SSH 可达", "能执行 sudo/systemctl"],
    },
]

PROVIDER_MAP = {item["key"]: item for item in PROVIDERS}

# 前端下拉与初始化建议共用
OS_FAMILIES = [
    {"key": "auto", "name": "自动识别", "pm": "自动", "hint": "连接后按 /etc/os-release 判断"},
    {"key": "debian", "name": "Debian / Ubuntu", "pm": "apt-get", "hint": "apt-get install -y git nginx python3"},
    {"key": "rhel", "name": "RHEL / CentOS / Rocky / openEuler", "pm": "dnf 或 yum", "hint": "dnf install -y git nginx python3"},
    {"key": "alpine", "name": "Alpine", "pm": "apk", "hint": "apk add git nginx python3"},
    {"key": "other", "name": "其他", "pm": "手动", "hint": "按发行版文档安装"},
]

INSTALL_HINTS = {
    "debian": {
        "git": "sudo apt-get update && sudo apt-get install -y git",
        "python3": "sudo apt-get install -y python3 python3-venv python3-pip",
        "nginx": "sudo apt-get install -y nginx",
        "node": (
            "curl -fsSL https://deb.nodesource.com/setup_20.x | sudo -E bash - && "
            "sudo apt-get install -y nodejs"
        ),
    },
    "rhel": {
        "git": "sudo dnf install -y git",
        "python3": "sudo dnf install -y python3 python3-pip",
        "nginx": "sudo dnf install -y nginx",
        "node": "sudo dnf module install -y nodejs:20",
    },
    "alpine": {
        "git": "sudo apk add git",
        "python3": "sudo apk add python3 py3-pip",
        "nginx": "sudo apk add nginx",
        "node": "sudo apk add nodejs npm",
    },
    "other": {
        "git": "用发行版包管理器安装 git",
        "python3": "安装 python3 与 venv",
        "nginx": "安装 nginx",
        "node": "安装 Node.js 20+",
    },
}
