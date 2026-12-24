"""Day21 现代版对照：向量化蓝色车牌定位与透视校正（第 7 周）。

对照原 `Day21/car/car.py`（159 行）的关键缺陷，均在本机 OpenCV 5.1 + NumPy 2.5 复现过：

| # | 原写法 | 问题 | 现代版修法 |
|---|---|---|---|
| 1 | 双重 `for i in range(480): for j in range(640):` 逐像素判断 | 30.7 万次 Python 循环，慢 | NumPy 向量化布尔掩码，快一个数量级 |
| 2 | `(img_HSV[:,:,0][i,j] - 115)**2 < 15**2` | **uint8 双重溢出**：减法下溢 + 平方溢出，H=90（本应排除）被算成 231²→113 < 225 误判为蓝色（实测 RuntimeWarning: overflow） | 先 `.astype(np.int16)` 再 `np.abs(h - 115) < 15` |
| 3 | `np.int0(box)` | NumPy 2.0 已移除，实测 `AttributeError` | `cv2.boxPoints(rect).astype(np.intp)` |
| 4 | `contours[num]` / `det_x / det_y` | 无轮廓时 IndexError，`det_y=0` 时除零；双条件 `det_x>max and det_y>max` 过严 | 空轮廓返回 None；`boundingRect` 先判 `h>0`；用「宽高比 + 面积」打分 |
| 5 | `cv2.dilate` 注释写"腐蚀5次"；`np.ones` 默认 float64 | 注释与 API 相反；核类型不规范 | 明确是膨胀，`np.ones((3,3), np.uint8)` |
| 6 | `findVertices` 用 `np.where(...)[0]` 取上下左右点、手写两条斜线公式 | 顶点顺序不确定、多个分母可能为 0 | 标准四顶点排序 `(x+y)` / `(x-y)` + `getPerspectiveTransform` |
| 7 | `os.getcwd()+"\\\\img\\\\3.jpg"` + `imshow` 写死 | 依赖 cwd，无 GUI 环境崩 | `Path` + CLI `--image/--output-dir`，默认无头 |

对照 Java：≈ 先做颜色空间掩码（向量化 ≈ OpenCV Mat 批量运算，而不是逐像素 Java for），
再形态学去噪 → 轮廓筛选 → 最小外接矩形 → 透视变换（单应性矩阵）。
"""
import argparse
import logging
import sys
from pathlib import Path

import cv2
import numpy as np

LOGGER = logging.getLogger("cv_plate_locator")
DEFAULT_IMAGE = Path(__file__).resolve().parent.parent / "Day21" / "car" / "img" / "3.jpg"


def read_image(path):
    p = Path(path)
    if not p.is_file():
        raise ValueError(f"图片不存在: {p}")
    img = cv2.imread(str(p))
    if img is None:
        raise ValueError(f"无法解码图片: {p}")
    return img


def preprocess(path, size=(640, 480)):
    """统一尺寸 + 高斯模糊 + 分离 BGR / HSV / 灰度。"""
    img = cv2.resize(read_image(path), size)
    blur = cv2.GaussianBlur(img, (5, 5), 0)
    b, _, r = cv2.split(blur)
    gray = cv2.cvtColor(blur, cv2.COLOR_BGR2GRAY)
    hsv = cv2.cvtColor(blur, cv2.COLOR_BGR2HSV)
    return {"bgr": img, "blur": blur, "b": b, "r": r, "gray": gray, "hsv": hsv}


def blue_plate_mask(bgr, hsv=None):
    """向量化蓝色车牌初筛。

    原版用 uint8 标量做 `h - 115` 再平方，低于 115 的色相先下溢成 200+，
    平方又溢出回 0~255，可能把非蓝色误判为蓝色；这里先提升到 int16，等价且无溢出。
    """
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV) if hsv is None else hsv
    h = hsv[:, :, 0].astype(np.int16)
    b = bgr[:, :, 0]
    r = bgr[:, :, 2]
    mask = ((np.abs(h - 115) < 15) & (b > 70) & (r < 40)).astype(np.uint8) * 255
    return mask


def enhance_mask(mask):
    """膨胀 + 闭运算 + 平滑 + 二值化，连通车牌蓝色区域。"""
    kernel_small = np.ones((3, 3), dtype=np.uint8)
    kernel_big = np.ones((7, 7), dtype=np.uint8)
    dilated = cv2.dilate(mask, kernel_small, iterations=5)  # 是膨胀，不是原注释说的腐蚀
    closed = cv2.morphologyEx(dilated, cv2.MORPH_CLOSE, kernel_big)
    smooth = cv2.GaussianBlur(closed, (5, 5), 0)
    _, binary = cv2.threshold(smooth, 100, 255, cv2.THRESH_BINARY)
    return binary


def find_plate_contour(binary, min_aspect=1.8):
    """按「宽高比 + 面积」挑出最可疑车牌轮廓；无候选时返回 None。"""
    found = cv2.findContours(binary, cv2.RETR_LIST, cv2.CHAIN_APPROX_SIMPLE)
    contours = found[0] if len(found) == 2 else found[1]  # 兼容 OpenCV 3/4/5
    best, best_area = None, 0
    for contour in contours:
        x, y, w, h = cv2.boundingRect(contour)
        if h <= 0 or w / h <= min_aspect:  # 先判 h>0，杜绝除零
            continue
        area = w * h
        if area > best_area:
            best, best_area = contour, area
    return best


def order_quad(points):
    """把任意顺序的 4 个顶点排成 [左上, 右上, 右下, 左下]。

    不依赖 `boxPoints` 的输出顺序，也不用原版脆弱的 np.where 取值。
    """
    pts = np.asarray(points, dtype=np.float32).reshape(4, 2)
    s = pts.sum(axis=1)
    d = np.diff(pts, axis=1).ravel()
    return np.array([pts[np.argmin(s)], pts[np.argmin(d)],
                     pts[np.argmax(s)], pts[np.argmax(d)]], dtype=np.float32)


def rectify_plate(bgr, contour, out_size=(440, 140)):
    """最小外接矩形 → 四顶点排序 → 透视变换拉正车牌。"""
    rect = cv2.minAreaRect(contour)
    box = cv2.boxPoints(rect).astype(np.intp)  # np.int0 已在 NumPy 2.0 移除
    quad = order_quad(box)
    w, h = out_size
    dst = np.float32([[0, 0], [w - 1, 0], [w - 1, h - 1], [0, h - 1]])
    mat = cv2.getPerspectiveTransform(quad, dst)
    return cv2.warpPerspective(bgr, mat, (w, h)), quad


def annotate(bgr, quad):
    """在原图上画出定位到的四边形。"""
    out = bgr.copy()
    pts = np.round(quad).astype(np.int32).reshape((-1, 1, 2))
    cv2.polylines(out, [pts], True, (0, 0, 255), 3)
    return out


def locate_plate(image_path, size=(640, 480), min_aspect=1.8, out_size=(440, 140)):
    """完整链路；找不到车牌时返回 contour=None 而不是抛 IndexError。"""
    prep = preprocess(image_path, size=size)
    mask = blue_plate_mask(prep["blur"], prep["hsv"])
    binary = enhance_mask(mask)
    contour = find_plate_contour(binary, min_aspect=min_aspect)
    result = {"image": str(image_path), "bgr": prep["bgr"],
              "binary": binary, "contour": contour, "rectified": None, "quad": None}
    if contour is not None:
        result["rectified"], result["quad"] = rectify_plate(prep["bgr"], contour, out_size)
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(prog="cv_plate_locator", description="Day21 现代版蓝色车牌定位")
    parser.add_argument("--image", default=str(DEFAULT_IMAGE), help="输入图片路径")
    parser.add_argument("--output-dir", default=None, help="保存标注图/二值图/校正图")
    parser.add_argument("--min-aspect", type=float, default=1.8)
    parser.add_argument("--display", action="store_true", help="弹窗显示（需 GUI 环境）")
    args = parser.parse_args(argv)

    try:
        result = locate_plate(args.image, min_aspect=args.min_aspect)
    except (RuntimeError, ValueError, cv2.error) as exc:
        LOGGER.error("%s", exc)
        return 1
    print(f"图片: {result['image']}  车牌定位: {'命中' if result['contour'] is not None else '未命中'}")
    if result["contour"] is not None:
        print(f"透视校正尺寸: {result['rectified'].shape[1]}x{result['rectified'].shape[0]}")
    if args.output_dir:
        out = Path(args.output_dir)
        out.mkdir(parents=True, exist_ok=True)
        cv2.imwrite(str(out / "binary.jpg"), result["binary"])
        if result["quad"] is not None:
            cv2.imwrite(str(out / "annotated.jpg"), annotate(result["bgr"], result["quad"]))
            cv2.imwrite(str(out / "rectified.jpg"), result["rectified"])
        print(f"已保存到 {out}")
    if args.display and result["quad"] is not None:
        cv2.imshow("annotated", annotate(result["bgr"], result["quad"]))
        cv2.imshow("binary", result["binary"])
        cv2.imshow("rectified", result["rectified"])
        cv2.waitKey(0)
        cv2.destroyAllWindows()
    return 0


if __name__ == "__main__":
    sys.exit(main())
