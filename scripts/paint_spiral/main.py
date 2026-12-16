# 範例：在小畫家畫螺旋
#
# 示範前景的滑鼠拖曳：開啟小畫家，找到白色畫布的範圍，然後按住滑鼠畫出一個螺旋。
#
# 用法：按 F10 執行。倒數 3 秒後腳本會控制滑鼠，畫完之前請不要移動滑鼠。
#       畫完後小畫家會留著讓你看；關閉時選「不要儲存」即可。
#
# 適用 Windows 10 的小畫家（mspaint）。Windows 11 的新版小畫家畫面不同，可能找不到畫布。
#
# 學到的指令：mouse_down／move／mouse_up（自己控制拖曳）、w.maximize、w.find_child、
#             capture 後用 numpy 分析畫面、math 計算座標。
import math
import subprocess

from bw import *

# ---------------------------------------------------------------------------
# 設定
# ---------------------------------------------------------------------------
TURNS = 6               # 螺旋繞幾圈
MAX_RADIUS = 250        # 最大半徑（像素）；畫布比較小時會自動縮小
STEP_DEGREES = 5        # 每一小段轉幾度：越小越圓滑，但畫得越久
STEP_DELAY = 0.003      # 每一小段之間停多久（秒）
WHITE = (255, 255, 255)  # 畫布的顏色（BGR 和 RGB 的白色都一樣）


def find_canvas(view):
    """
    在小畫家的畫面中找出白色畫布的範圍（螢幕座標）。

    畫布在 MSPaintView 的左上角（有幾個像素的邊界），大小每台電腦不同，
    所以把整個區域截圖，從左上角往右、往下數有多少個連續的白色像素。
    capture() 回傳的是 numpy 陣列：image[y, x] 是一個像素的 (B, G, R)。
    """
    area = view.client_region
    image = capture(area)
    start = 10                                   # 從邊界內 10 像素開始量
    if tuple(image[start, start]) != WHITE:
        return None                              # 那裡不是白色：找不到畫布

    row = image[start]                           # 第 start 列的所有像素
    width = start
    while width < area.width and tuple(row[width]) == WHITE:
        width += 1
    column = image[:, start]                     # 第 start 欄的所有像素
    height = start
    while height < area.height and tuple(column[height]) == WHITE:
        height += 1
    # 量到的是「到第一個非白色像素為止」，左上角大約在 (5, 5)
    return Region(area.left + 5, area.top + 5, width - 5, height - 5)


def spiral_points(center, radius):
    """產生螺旋上的每一個點：角度越轉越多，半徑從 0 慢慢變大到 radius。"""
    total_steps = TURNS * 360 // STEP_DEGREES
    for i in range(total_steps + 1):
        angle = math.radians(i * STEP_DEGREES)
        r = radius * i / total_steps
        yield (int(center.x + r * math.cos(angle)), int(center.y + r * math.sin(angle)))


# 1. 開啟小畫家並放大
if Window.find(class_name="MSPaintApp"):
    log("請先關閉已開啟的小畫家，避免畫到你的圖片上", level="error")
    stop()
subprocess.Popen("mspaint.exe")
w = Window.wait(class_name="MSPaintApp", timeout=10)
if w is None:
    log("小畫家沒有開啟", level="error")
    stop()
w.maximize()
w.activate()
sleep(1.5)                                       # 等小畫家畫完整個介面

# 2. 找畫布
view = w.find_child(class_name="MSPaintView")
canvas = find_canvas(view) if view else None
if canvas is None:
    log("找不到白色的畫布（可能是 Windows 11 的新版小畫家）", level="error")
    stop()
log(f"畫布範圍：{tuple(canvas)}")

radius = min(MAX_RADIUS, canvas.width // 2 - 20, canvas.height // 2 - 20)
if radius < 30:
    log("畫布太小了，請把小畫家的畫布調大一點", level="error")
    stop()
center = canvas.center

# 3. 倒數，提醒使用者
for n in (3, 2, 1):
    log(f"{n} 秒後開始畫，請不要移動滑鼠…")
    sleep(1)

# 4. 畫螺旋：移到起點 → 按住 → 沿著每個點移動 → 放開
points = list(spiral_points(center, radius))
w.activate()
move(points[0])
mouse_down()
try:
    for p in points[1:]:
        move(p)
        sleep(STEP_DELAY)
finally:
    mouse_up()       # 不論畫完、出錯或按 F10 停止，都要放開滑鼠
log(f"畫完了：{TURNS} 圈、{len(points)} 個點。關閉小畫家時選「不要儲存」即可")
