import os
import platform
import shutil
from datetime import datetime
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError


async def get_current_time(timezone: str):
    try:
        now = datetime.now(ZoneInfo(timezone))
    except (ZoneInfoNotFoundError, ValueError):
        return {'ok': False, 'error': 'Fuso orario IANA non valido'}
    return {'ok': True, 'timezone': timezone, 'datetime': now.isoformat(timespec='seconds')}


async def get_system_status():
    disk = shutil.disk_usage(os.path.expanduser('~'))
    result = {'ok': True, 'os': platform.system(), 'logical_cpus': os.cpu_count(),
              'disk_free_gib': round(disk.free / 2**30, 2)}
    try:
        with open('/proc/meminfo', encoding='utf-8') as file:
            mem = {line.split(':')[0]: int(line.split()[1]) for line in file if len(line.split()) >= 2}
        result['memory_available_gib'] = round(mem['MemAvailable'] / 2**20, 2)
    except (OSError, KeyError, ValueError):
        pass
    return result
