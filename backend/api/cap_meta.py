"""
能力清单接口：GET /api/capabilities

用途：
- 答辩/运维现场可直接展示"系统有哪些能力、各自优先级、匹配规则、是否启用"
- 改完 data/capabilities.json 后调用本接口即热加载（不需要重启后端）

注意：只暴露声明，不暴露 handler 实现与内部实现路径。
"""
from fastapi import APIRouter

from core import capabilities

router = APIRouter()


@router.get("/capabilities")
async def list_capabilities(reload: bool = False):
    """列出能力注册表；reload=true 时先重新读取 manifest"""
    if reload:
        capabilities.reload()
    return {
        "manifest": str(capabilities.manifest_path()),
        "fallback": capabilities.fallback_name(),
        "count": len(capabilities.describe()),
        "capabilities": capabilities.describe(),
    }
