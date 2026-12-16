# 範例：基本的迴圈、延遲與日誌，不會操作滑鼠鍵盤，可以放心執行。
# 執行中可以按 F9 暫停/繼續、F10 停止。
from bw import *

log("開始執行，按 F9 暫停/繼續，按 F10 停止")

for i in range(1, 31):
    # 讀取目前滑鼠位置與該點顏色
    pos = position()
    log(f"第 {i} 次：滑鼠在 {pos}，顏色 {pixel_hex(pos)}")
    sleep(1)  # 延遲 1 秒；等待期間按 F10 也會立刻停止

log("執行完畢")
