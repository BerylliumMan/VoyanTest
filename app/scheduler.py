"""
定时任务调度模块
支持 Cron 表达式定时执行测试
"""

import asyncio
import logging
from datetime import datetime
from app.tz import now as tz_now
from typing import Optional, Callable, Dict, List
from dataclasses import dataclass, field

from croniter import croniter

logger = logging.getLogger(__name__)


def task_environment_id(task) -> Optional[int]:
    """033（US6）：调度任务执行环境解析——``environment_id`` 列优先，
    兼容旧数据 ``description="environment_id=<id>"`` 约定。"""
    env_id = getattr(task, "environment_id", None)
    if env_id:
        try:
            return int(env_id)
        except (TypeError, ValueError):
            return None
    desc = str(getattr(task, "description", "") or "").strip()
    if desc.startswith("environment_id="):
        try:
            return int(desc.split("=", 1)[1].strip())
        except ValueError:
            return None
    return None


@dataclass
class ScheduledTask:
    """定时任务定义"""
    id: str
    name: str
    cron_expression: str
    task_type: str  # testcase, module, project
    target_id: int
    enabled: bool = True
    description: str = ""
    # 033（US6）：调度环境绑定（api_case/api_scenario 执行时使用；兼容旧 description 约定）
    environment_id: Optional[int] = None
    last_run: Optional[datetime] = None
    next_run: Optional[datetime] = None
    run_count: int = 0
    fail_count: int = 0
    created_at: datetime = field(default_factory=tz_now)
    
    def calculate_next_run(self, base_time: datetime = None) -> Optional[datetime]:
        """计算下次执行时间"""
        try:
            itr = croniter(self.cron_expression, base_time or tz_now())
            return itr.get_next(datetime)
        except ValueError:
            logger.exception("计算下次执行时间失败")
            return None


class TaskScheduler:
    """定时任务调度器"""
    
    def __init__(self):
        self._leader_conn = None
        self.tasks: Dict[str, ScheduledTask] = {}
        self._running = False
        self._task_handles: Dict[str, asyncio.Task] = {}
        self._check_interval = 60  # 检查间隔（秒）
        self._executor: Optional[Callable] = None
        self._lock = asyncio.Lock()
    
    def set_executor(self, executor: Callable):
        """设置任务执行器"""
        self._executor = executor

    async def load_from_db(self):
        """从 DB ScheduledTask 表加载任务到内存调度器。"""
        try:
            from app.database import AsyncSessionLocal
            from app.models.gen import ScheduledTask as DBScheduledTask
            from sqlalchemy import select

            async with AsyncSessionLocal() as db:
                result = await db.execute(
                    select(DBScheduledTask).where(DBScheduledTask.enabled == True)
                )
                db_tasks = result.scalars().all()
                for t in db_tasks:
                    task = ScheduledTask(
                        id=str(t.id),
                        name=t.name,
                        cron_expression=t.cron_expression or "",
                        task_type=t.task_type,
                        target_id=t.target_id,
                        enabled=t.enabled,
                        description=t.description or "",
                        environment_id=getattr(t, "environment_id", None),
                        last_run=t.last_run_at,
                        next_run=t.next_run_at,
                        run_count=t.run_count or 0,
                    )
                    async with self._lock:
                        self.tasks[task.id] = task
                    logger.info("从 DB 加载定时任务: %s (cron: %s)", task.name, task.cron_expression)
        except Exception as e:
            logger.warning("从 DB 加载定时任务失败: %s", e)

    def _arm(self, task: ScheduledTask) -> None:
        """调度器已运行且任务启用时，重启该任务的等待循环。"""
        if not self._running or not task.enabled:
            return
        old = self._task_handles.pop(task.id, None)
        if old is not None:
            old.cancel()
        self._task_handles[task.id] = asyncio.create_task(
            self._schedule_task(task), name=f"sched-{task.id}"
        )

    async def add_task(self, task_id: str, name: str, cron_expression: str,
                 task_type: str, target_id: int, enabled: bool = True,
                 description: str = "", environment_id: Optional[int] = None) -> ScheduledTask:
        """
        添加定时任务

        Args:
            task_id: 任务唯一标识
            name: 任务名称
            cron_expression: Cron 表达式，如 "0 9 * * 1-5"（工作日早上9点）
            task_type: 任务类型 (testcase/module/project)
            target_id: 目标ID
            enabled: 是否启用
            
        Returns:
            ScheduledTask: 创建的任务
        """
        await self.remove_task(task_id)
        task = ScheduledTask(
            id=task_id,
            name=name,
            cron_expression=cron_expression,
            task_type=task_type,
            target_id=target_id,
            enabled=enabled,
            description=description or "",
            environment_id=environment_id,
        )
        task.next_run = task.calculate_next_run()
        async with self._lock:
            self.tasks[task_id] = task
        self._arm(task)
        logger.info("添加定时任务: %s (%s), 下次执行: %s", name, cron_expression, task.next_run)
        return task
    
    async def remove_task(self, task_id: str) -> bool:
        """移除定时任务"""
        async with self._lock:
            if task_id in self.tasks:
                if task_id in self._task_handles:
                    self._task_handles[task_id].cancel()
                    del self._task_handles[task_id]
                del self.tasks[task_id]
                logger.info("移除定时任务: %s", task_id)
                return True
        return False
    
    async def enable_task(self, task_id: str) -> bool:
        """启用任务"""
        async with self._lock:
            if task_id in self.tasks:
                self.tasks[task_id].enabled = True
                self.tasks[task_id].next_run = self.tasks[task_id].calculate_next_run()
                logger.info("启用定时任务: %s", task_id)
                return True
        return False
    
    async def disable_task(self, task_id: str) -> bool:
        """禁用任务"""
        async with self._lock:
            if task_id in self.tasks:
                self.tasks[task_id].enabled = False
                if task_id in self._task_handles:
                    self._task_handles[task_id].cancel()
                    del self._task_handles[task_id]
                logger.info("禁用定时任务: %s", task_id)
                return True
        return False
    
    async def update_task_cron(self, task_id: str, cron_expression: str) -> bool:
        """更新任务的 Cron 表达式"""
        async with self._lock:
            if task_id in self.tasks:
                task = self.tasks[task_id]
                task.cron_expression = cron_expression
                task.next_run = task.calculate_next_run()
                logger.info("更新任务 %s 的 Cron 表达式: %s, 下次执行: %s", task_id, cron_expression, task.next_run)
                return True
        return False
    
    async def get_task(self, task_id: str) -> Optional[ScheduledTask]:
        """获取任务信息"""
        async with self._lock:
            return self.tasks.get(task_id)
    
    async def get_all_tasks(self) -> List[ScheduledTask]:
        """获取所有任务"""
        async with self._lock:
            return list(self.tasks.values())
    
    async def get_enabled_tasks(self) -> List[ScheduledTask]:
        """获取所有启用的任务"""
        async with self._lock:
            return [t for t in self.tasks.values() if t.enabled]
    
    async def start(self):
        """启动调度器"""
        if self._running:
            logger.warning("调度器已在运行")
            return
        
        # 062：多 worker 下用 PostgreSQL advisory lock 选主，只有 leader 装载任务。
        if not await self._acquire_leader():
            logger.info("当前 worker 不是调度 leader，跳过定时任务装载")
            return

        # 从 DB 加载任务
        await self.load_from_db()
        
        self._running = True
        logger.info("定时任务调度器已启动")
        
        # 启动所有启用的任务
        enabled = await self.get_enabled_tasks()
        for task in enabled:
            handle = asyncio.create_task(self._schedule_task(task), name=f"sched-{task.id}")
            self._task_handles[task.id] = handle
        
        # 后台检查循环：清理已完成的任务句柄
        async def _check_loop():
            while self._running:
                try:
                    async with self._lock:
                        stale = [tid for tid, h in self._task_handles.items()
                                 if h.done()]
                        for tid in stale:
                            self._task_handles.pop(tid, None)
                except Exception:
                    pass
                await asyncio.sleep(self._check_interval)
        asyncio.create_task(_check_loop())
    
    async def _acquire_leader(self) -> bool:
        try:
            from app import database as db_mod

            engine = getattr(db_mod, "engine", None)
            if engine is None:
                return True
            if engine.dialect.name != "postgresql":
                return True
            from sqlalchemy import text

            conn = await engine.connect()
            # 090：advisory lock 是会话级锁，不需要事务；AUTOCOMMIT 避免连接
            # 长期停留在 idle in transaction（会占连接并干扰迁移/运维观察）。
            try:
                await conn.execution_options(isolation_level="AUTOCOMMIT")
            except Exception:  # noqa: BLE001 - 非 PostgreSQL 驱动不支持时忽略
                logger.debug("设置 scheduler advisory 连接 AUTOCOMMIT 失败", exc_info=True)
            got = await conn.scalar(text("SELECT pg_try_advisory_lock(918273645)"))
            if got:
                self._leader_conn = conn
                return True
            await conn.close()
            return False
        except Exception:  # noqa: BLE001 - 拿不到锁时退化为单实例行为
            logger.warning("调度 leader 选主失败，按单实例运行", exc_info=True)
            return True

    def _release_leader(self) -> None:
        conn = self._leader_conn
        self._leader_conn = None
        if conn is not None:
            try:
                import asyncio

                asyncio.create_task(conn.close())
            except Exception:  # noqa: BLE001
                pass

    async def stop(self):
        """停止调度器"""
        self._running = False
        self._release_leader()
        
        # 取消所有任务
        for handle in self._task_handles.values():
            handle.cancel()
        self._task_handles.clear()
        
        logger.info("定时任务调度器已停止")
    
    async def _schedule_task(self, task: ScheduledTask):
        """调度单个任务"""
        while self._running and task.enabled:
            if not task.next_run:
                task.next_run = task.calculate_next_run()
            
            if not task.next_run:
                logger.error("任务 %s 无法计算下次执行时间", task.id)
                break
            
            # 计算等待时间
            now = tz_now()
            wait_seconds = (task.next_run - now).total_seconds()
            
            if wait_seconds > 0:
                logger.debug("任务 %s 将在 %.0f 秒后执行", task.id, wait_seconds)
                try:
                    await asyncio.sleep(wait_seconds)
                except asyncio.CancelledError:
                    break
            
            # 执行任务
            if self._running and task.enabled:
                await self._execute_task(task)
                
                # 更新执行统计
                task.last_run = tz_now()
                task.run_count += 1
                
                # 计算下次执行时间
                task.next_run = task.calculate_next_run()
    
    async def _execute_task(self, task: ScheduledTask):
        """执行定时任务"""
        logger.info("执行定时任务: %s (%s:%s)", task.name, task.task_type, task.target_id)
        
        if not self._executor:
            logger.error("未设置任务执行器")
            return
        
        try:
            await self._executor(task)
        except Exception:  # noqa: BLE001 - executor 为任意 callable，必须吞掉所有异常以保持调度循环健壮
            logger.exception("定时任务执行失败")
            task.fail_count += 1
    
    async def run_task_now(self, task_id: str) -> bool:
        """立即执行指定任务"""
        task = await self.get_task(task_id)
        if not task:
            return False
        
        handle = asyncio.create_task(self._execute_task(task), name=f"sched-exec-{task_id}")
        self._task_handles[task_id] = handle
        handle.add_done_callback(lambda _: self._task_handles.pop(task_id, None))
        return True


# 常用 Cron 表达式示例
CRON_EXAMPLES = {
    "每小时": "0 * * * *",
    "每天凌晨2点": "0 2 * * *",
    "工作日早上9点": "0 9 * * 1-5",
    "每周一早上8点": "0 8 * * 1",
    "每月1号凌晨3点": "0 3 1 * *",
    "每15分钟": "*/15 * * * *",
    "每30分钟": "*/30 * * * *",
    "每天早上8点和晚上8点": "0 8,20 * * *",
}


def validate_cron_expression(expression: str) -> bool:
    """验证 Cron 表达式是否有效"""
    try:
        croniter(expression)
        return True
    except ValueError:
        return False


def get_next_run_times(expression: str, count: int = 5) -> List[datetime]:
    """获取接下来几次的执行时间"""
    try:
        itr = croniter(expression, tz_now())
        return [itr.get_next(datetime) for _ in range(count)]
    except ValueError:
        return []


# 全局调度器实例
scheduler = TaskScheduler()


async def start_scheduler():
    """启动全局调度器"""
    await scheduler.start()


async def stop_scheduler():
    """停止全局调度器"""
    await scheduler.stop()
