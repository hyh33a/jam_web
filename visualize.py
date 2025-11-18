#!/usr/bin/env python3
# -*- coding: utf-8 -*-

"""
visualize.py  (NDJSON 专用版)
-----------------------------------------------
- 仅支持 NDJSON 输入（每行一个 JSON 对象）
- 时间戳优先级：src_timestamp > timestamp > payload.timestamp/time/ts
- 业务数据位于 payload.{EMD.sps, ND.topo}
- 严格有向拓扑：仅用 ND.topo（pid->rid），自环剔除
- 圆环布局（全时域节点集合、数字优先排序），布局固定
- SPS 归一化：rolling 或 fixed
- 进程池并行渲染每一帧，主进程按序写入视频
- 可选导出：每帧边 CSV、部分帧 PNG
"""

import argparse
import io
import json
import os
import shutil
import tempfile
from concurrent.futures import ProcessPoolExecutor, as_completed
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

import matplotlib as mpl
import numpy as np
import pandas as pd

mpl.rcParams["figure.max_open_warning"] = 0
import imageio.v2 as imageio
import matplotlib.pyplot as plt
import networkx as nx
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.ticker import MaxNLocator, MultipleLocator
from PIL import Image
from tqdm import tqdm

# ---------------- NumPy 2.x 兼容性补丁 ----------------
if not hasattr(np, "alltrue"):
    np.alltrue = np.all  # type: ignore[attr-defined]


# ============================== 参数 ==============================


def default_tmp_dir() -> str:
    pid = os.getpid()
    shm = Path("/dev/shm")
    if shm.exists() and shm.is_dir():
        return str(shm / f"mesh_vis_{pid}")
    return str(Path(tempfile.gettempdir()) / f"mesh_vis_{pid}")


def parse_args():
    ap = argparse.ArgumentParser()
    ap.add_argument(
        "--input", required=True, help="NDJSON 文件路径（每行一个 JSON 对象）"
    )
    ap.add_argument(
        "--fps", type=int, default=2, help="视频帧率（一包一帧；视频时长=样本数/FPS）"
    )
    ap.add_argument(
        "--dpi", type=int, default=150, help="图像 DPI（影响帧 PNG 与视频分辨率）"
    )

    # 线宽固定窗口（必填）+ 目标线宽区间
    ap.add_argument(
        "--edge-wvmin", type=float, required=True, help="线宽窗口下界（CQI）"
    )
    ap.add_argument(
        "--edge-wvmax", type=float, required=True, help="线宽窗口上界（CQI）"
    )
    ap.add_argument("--edge-min", type=float, default=0.2, help="边线宽下限（pt）")
    ap.add_argument("--edge-max", type=float, default=3.0, help="边线宽上限（pt）")

    # 颜色固定窗口（必填）
    ap.add_argument(
        "--edge-vmin", type=float, required=True, help="颜色映射下界（CQI）"
    )
    ap.add_argument(
        "--edge-vmax", type=float, required=True, help="颜色映射上界（CQI）"
    )
    ap.add_argument(
        "--edge-cmap",
        default="viridis",
        help="Matplotlib colormap 名称，如 viridis/cividis",
    )

    ap.add_argument(
        "--sps-max-ticks",
        type=int,
        default=12,
        help="SPS 热力图横轴最大刻度数（避免标签过密）",
    )

    # === SPS 归一化模式与参数 ===
    ap.add_argument(
        "--sps-norm-mode",
        choices=["rolling", "fixed"],
        default="rolling",
        help="SPS 归一化模式：rolling=窗口内min–max；fixed=固定标尺[min,max]到0..255",
    )
    ap.add_argument(
        "--sps-rolling-window",
        type=int,
        default=300,
        help="rolling 窗口长度（帧）。窗口内 min–max → 0..255",
    )
    ap.add_argument(
        "--sps-fixed-max",
        type=float,
        default=None,
        help="fixed 模式下的最大值（映射到 255）。需与 --sps-norm-mode=fixed 配合",
    )
    ap.add_argument(
        "--sps-fixed-min",
        type=float,
        default=0.0,
        help="fixed 模式下的最小值（映射到 0）。默认 0。",
    )

    # 是否显示颜色条
    ap.add_argument(
        "--show-colorbar", action="store_true", help="显示颜色条（SPS 热力图 + 拓扑图）"
    )

    # 越界光晕
    ap.add_argument(
        "--highlight-glow",
        action="store_true",
        help="对越界边绘制半透明光晕区域（默认关闭）",
    )
    ap.add_argument(
        "--highlight-glow-scale",
        type=float,
        default=2.2,
        help="光晕宽度 = 主线宽度 * scale",
    )
    ap.add_argument(
        "--highlight-glow-alpha", type=float, default=0.20, help="光晕透明度（0~1）"
    )

    # 保存控制（解耦）
    ap.add_argument(
        "--save-root",
        required=True,
        help="永久化输出根目录（包含视频、CSV、帧 PNG 等）",
    )
    ap.add_argument(
        "--save-frames",
        default="none",
        help="是否保留帧 PNG：'none'|'all'|索引/区间，如 0,5,10-12",
    )
    ap.add_argument(
        "--save-edges",
        default="none",
        help="是否导出边 CSV：'none'|'all'|索引/区间，如 0,5,10-12",
    )

    # RAM 磁盘临时目录
    ap.add_argument(
        "--tmp-dir",
        default=default_tmp_dir(),
        help="并行渲染的临时目录（优先 /dev/shm/mesh_vis_*）",
    )

    ap.add_argument(
        "--workers",
        type=int,
        default=os.cpu_count() or 4,
        help="并行进程数（建议 <= CPU 核心数）",
    )
    return ap.parse_args()


# ============================== 输入解析（NDJSON） ==============================


def _parse_iso_ts(ts_raw: Any) -> Optional[datetime]:
    if not ts_raw:
        return None
    try:
        return datetime.fromisoformat(str(ts_raw).replace("Z", "").replace("z", ""))
    except Exception:
        return None


def load_packets_ndjson(path: Path) -> List[Dict[str, Any]]:
    """按 NDJSON 逐行读取；返回带 _ts（排序用）的对象列表。"""
    packets: List[Dict[str, Any]] = []
    with path.open("r", encoding="utf-8", errors="ignore") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                obj = json.loads(line)
            except Exception:
                continue

            # 时间戳优先级：src_timestamp > timestamp > payload.timestamp/time/ts
            ts = (
                _parse_iso_ts(obj.get("src_timestamp"))
                or _parse_iso_ts(obj.get("timestamp"))
                or _parse_iso_ts(((obj.get("payload") or {}).get("timestamp")))
                or _parse_iso_ts(((obj.get("payload") or {}).get("time")))
                or _parse_iso_ts(((obj.get("payload") or {}).get("ts")))
            )
            if not ts:
                continue

            obj["_ts"] = ts
            packets.append(obj)

    # 优先按时间排序；同一时刻可按 packet_idx 次序（若有）
    def sort_key(d: Dict[str, Any]):
        pidx = d.get("packet_idx")
        try:
            return (d["_ts"], int(pidx) if pidx is not None else 0)
        except Exception:
            return (d["_ts"], 0)

    packets.sort(key=sort_key)
    return packets


# ============================== 数据提取与工具 ==============================


def extract_sps(pkt: Dict[str, Any]) -> List[Any]:
    """取 payload.EMD.sps（长度补齐至8）。"""
    sps = ((pkt.get("payload") or {}).get("EMD") or {}).get("sps") or []
    vals = list(sps)[:8] + [None] * max(0, 8 - len(sps))
    return vals


def collect_all_nodes(packets: List[Dict[str, Any]]) -> List[str]:
    """全时域收集节点 ID；数字优先排序，保证圆环布局稳定。"""
    nodes: Set[str] = set()
    for pkt in packets:
        topo = ((pkt.get("payload") or {}).get("ND") or {}).get("topo") or []
        for entry in topo:
            pid = entry.get("pid")
            if pid is not None:
                nodes.add(str(pid))
            for nb in entry.get("nbs") or []:
                rid = nb.get("rid")
                if rid is not None:
                    nodes.add(str(rid))

    def key_fn(x: str):
        try:
            return (0, int(x))
        except Exception:
            return (1, x)

    return sorted(nodes, key=key_fn)


def build_edges_directed(pkt: Dict[str, Any]) -> List[Tuple[str, str, int]]:
    """严格有向：仅使用 ND.topo，pid -> rid，忽略自环。"""
    topo = ((pkt.get("payload") or {}).get("ND") or {}).get("topo") or []
    edges: List[Tuple[str, str, int]] = []
    for entry in topo:
        pid = str(entry.get("pid"))
        for nb in entry.get("nbs") or []:
            rid = str(nb.get("rid"))
            if rid == pid:
                continue
            try:
                w = int(nb.get("cqi"))
            except Exception:
                continue
            edges.append((pid, rid, w))
    return edges


def parse_index_selection(sel: str, total: int) -> Optional[Set[int]]:
    s = sel.strip().lower()
    if s == "none":
        return set()
    if s == "all":
        return None
    keep: Set[int] = set()
    for token in s.split(","):
        token = token.strip()
        if not token:
            continue
        if "-" in token:
            a, b = token.split("-", 1)
            try:
                start = int(a)
                end = int(b)
            except ValueError:
                continue
            if start > end:
                start, end = end, start
            for i in range(start, end + 1):
                if 0 <= i < total:
                    keep.add(i)
        else:
            try:
                i = int(token)
            except ValueError:
                continue
            if 0 <= i < total:
                keep.add(i)
    return keep


def should_keep(idx: int, sel: Optional[Set[int]]) -> bool:
    if sel is None:
        return True
    return idx in sel


# ============================== 绘图（PIL.Image） ==============================


def fig_to_pil(fig: plt.Figure) -> Image.Image:
    canvas = FigureCanvasAgg(fig)
    canvas.draw()
    buf = io.BytesIO(canvas.buffer_rgba())
    img = Image.frombuffer(
        "RGBA", canvas.get_width_height(), buf.getvalue(), "raw", "RGBA", 0, 1
    )
    return img.convert("RGB")


def draw_sps_heatmap_img(
    history_norm255: np.ndarray, dpi: int, max_ticks: int, show_colorbar: bool
) -> Image.Image:
    T = history_norm255.shape[1]
    fig = plt.figure(figsize=(8, 3), dpi=dpi)
    ax = fig.add_subplot(1, 1, 1)
    im = ax.imshow(
        history_norm255,
        interpolation="nearest",
        aspect="auto",
        origin="lower",
        extent=[0, T, 0, 8],
        vmin=0,
        vmax=255,
    )
    ax.set_xlabel("Packet index (time →)")
    ax.set_ylabel("Channel (0..7)")

    if T <= max_ticks:
        ax.xaxis.set_major_locator(MaxNLocator(integer=True))
    else:
        step = max(1, int(np.ceil(T / max_ticks)))
        ax.xaxis.set_major_locator(MultipleLocator(base=step))
        ax.xaxis.set_major_formatter(
            lambda v, pos=None: str(int(v)) if abs(v - int(v)) < 1e-6 else ""
        )

    ax.yaxis.set_major_locator(MultipleLocator(base=1))
    ax.set_ylim(0, 8)
    ax.set_xlim(0, T)

    if show_colorbar:
        cb = fig.colorbar(im, ax=ax)
        cb.set_label("SPS (normalized 0–255)")

    fig.tight_layout()
    img = fig_to_pil(fig)
    plt.close(fig)
    return img


def compute_circular_layout(nodes_global: List[str]):
    G = nx.DiGraph()
    G.add_nodes_from(nodes_global)
    pos = nx.circular_layout(G)
    return pos


def _normalize_clip(x: float, vmin: float, vmax: float) -> float:
    if vmax <= vmin:
        return 0.0
    t = (x - vmin) / (vmax - vmin)
    return float(0.0 if t < 0.0 else 1.0 if t > 1.0 else t)


def draw_directed_graph_img(
    nodes_global: List[str],
    edges_uvwt: List[Tuple[str, str, int]],
    pos: dict,
    dpi: int,
    width_vmin: float,
    width_vmax: float,
    edge_min: float,
    edge_max: float,
    color_vmin: float,
    color_vmax: float,
    edge_cmap: str,
    show_colorbar: bool,
    highlight_glow: bool,
    highlight_glow_scale: float,
    highlight_glow_alpha: float,
) -> Image.Image:
    G = nx.DiGraph()
    G.add_nodes_from(nodes_global)
    for u, v, w in edges_uvwt:
        G.add_edge(u, v, weight=float(w))

    edges_list = list(G.edges())
    raw_ws = [float(G[u][v].get("weight", 0.0)) for (u, v) in edges_list]

    widths = [
        edge_min + _normalize_clip(w, width_vmin, width_vmax) * (edge_max - edge_min)
        for w in raw_ws
    ]

    if color_vmax <= color_vmin:
        color_vmax = color_vmin + 1e-6
    cmap = plt.get_cmap(edge_cmap)
    norm = mpl.colors.Normalize(vmin=color_vmin, vmax=color_vmax, clip=True)
    base_colors = [cmap(norm(w)) for w in raw_ws]

    low_mask = [w < color_vmin for w in raw_ws]
    high_mask = [w > color_vmax for w in raw_ws]

    fig = plt.figure(figsize=(8, 5), dpi=dpi)
    ax = fig.add_subplot(1, 1, 1)

    if highlight_glow:
        low_edges = [e for e, m in zip(edges_list, low_mask) if m]
        low_colors = [c for c, m in zip(base_colors, low_mask) if m]
        low_widths = [
            max(edge_min, w * float(highlight_glow_scale))
            for w, m in zip(widths, low_mask)
            if m
        ]
        if low_edges:
            nx.draw_networkx_edges(
                G,
                pos=pos,
                edgelist=low_edges,
                width=low_widths,
                edge_color=low_colors,
                alpha=float(highlight_glow_alpha),
                arrows=True,
                ax=ax,
            )

        high_edges = [e for e, m in zip(edges_list, high_mask) if m]
        high_colors = [c for c, m in zip(base_colors, high_mask) if m]
        high_widths = [
            max(edge_min, w * float(highlight_glow_scale))
            for w, m in zip(widths, high_mask)
            if m
        ]
        if high_edges:
            nx.draw_networkx_edges(
                G,
                pos=pos,
                edgelist=high_edges,
                width=high_widths,
                edge_color=high_colors,
                alpha=float(highlight_glow_alpha),
                arrows=True,
                ax=ax,
            )

    nx.draw_networkx_edges(
        G,
        pos=pos,
        edgelist=edges_list,
        width=widths,
        edge_color=base_colors,
        arrows=True,
        ax=ax,
    )
    nx.draw_networkx_nodes(G, pos=pos, node_size=600, ax=ax)
    nx.draw_networkx_labels(G, pos=pos, font_size=8, ax=ax)

    if show_colorbar:
        mappable = mpl.cm.ScalarMappable(norm=norm, cmap=cmap)
        cb = fig.colorbar(mappable, ax=ax)
        cb.set_label("CQI (fixed color window)")

    fig.tight_layout()
    img = fig_to_pil(fig)
    plt.close(fig)
    return img


def draw_stats_panel_img(
    cur_min: float, cur_med: float, cur_max: float, dpi: int
) -> Image.Image:
    fig = plt.figure(figsize=(8, 1.0), dpi=dpi)
    ax = fig.add_subplot(1, 1, 1)
    ax.axis("off")
    line = f"Current frame CQI:  min={cur_min:.2f},  median={cur_med:.2f},  max={cur_max:.2f}"
    ax.text(0.02, 0.55, line, transform=ax.transAxes, va="center", ha="left")
    fig.tight_layout(pad=0.4)
    img = fig_to_pil(fig)
    plt.close(fig)
    return img


def stack_images_vertically_img(*images: Image.Image) -> Image.Image:
    w = max(img.width for img in images)
    h = sum(img.height for img in images)
    canvas = Image.new("RGB", (w, h), (255, 255, 255))
    y = 0
    for img in images:
        canvas.paste(img, (0, y))
        y += img.height
    return canvas


def pad_to_multiple(img: Image.Image, m: int = 16, fill=(255, 255, 255)) -> Image.Image:
    w, h = img.size
    W = ((w + m - 1) // m) * m
    H = ((h + m - 1) // m) * m
    if (W, H) == (w, h):
        return img
    canvas = Image.new(img.mode, (W, H), fill)
    canvas.paste(img, (0, 0))
    return canvas


# ============================== 子进程渲染 ==============================


def _worker_render_one(
    idx: int,
    sps_memmap_path: str,
    T_total: int,
    edges_this_frame: List[Tuple[str, str, int]],
    nodes_global: List[str],
    pos: dict,
    dpi: int,
    sps_max_ticks: int,
    width_vmin: float,
    width_vmax: float,
    edge_min: float,
    edge_max: float,
    color_vmin: float,
    color_vmax: float,
    edge_cmap: str,
    show_colorbar: bool,
    highlight_glow: bool,
    highlight_glow_scale: float,
    highlight_glow_alpha: float,
    out_png_path: str,
) -> int:
    sps_norm_all = np.load(sps_memmap_path, mmap_mode="r")  # (8, T_total)
    hist = np.asarray(sps_norm_all[:, : idx + 1])  # (8, idx+1)

    ws = [float(w) for _, _, w in edges_this_frame] or [0.0]
    cur_min = float(np.min(ws))
    cur_med = float(np.median(ws))
    cur_max = float(np.max(ws))

    sps_img = draw_sps_heatmap_img(
        hist, dpi=dpi, max_ticks=sps_max_ticks, show_colorbar=show_colorbar
    )
    topo_img = draw_directed_graph_img(
        nodes_global,
        edges_this_frame,
        pos,
        dpi,
        width_vmin,
        width_vmax,
        edge_min,
        edge_max,
        color_vmin,
        color_vmax,
        edge_cmap,
        show_colorbar,
        highlight_glow,
        highlight_glow_scale,
        highlight_glow_alpha,
    )
    panel_img = draw_stats_panel_img(cur_min, cur_med, cur_max, dpi)

    frame_img = stack_images_vertically_img(sps_img, topo_img, panel_img)
    frame_img = pad_to_multiple(frame_img, m=16, fill=(255, 255, 255))
    Path(out_png_path).parent.mkdir(parents=True, exist_ok=True)
    frame_img.save(out_png_path, format="PNG", dpi=(dpi, dpi))
    return idx


# ============================== 导出工具 ==============================


def write_sps_all_csv(rows: List[Dict[str, Any]], save_root: Path):
    if not rows:
        return
    out_dir = save_root / "sps"
    out_dir.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame(
        rows, columns=["timestamp", "packet_idx"] + [f"ch{k}" for k in range(8)]
    )
    df.to_csv(out_dir / "sps_all.csv", index=False)


def write_edges_csv_for_packet(
    ts: datetime, idx: int, edges_dir: List[Tuple[str, str, int]], save_root: Path
):
    ts_tag = ts.strftime("%Y%m%d_%H%M%S_%f")
    out_dir = save_root / "edges"
    out_dir.mkdir(parents=True, exist_ok=True)
    df = pd.DataFrame(edges_dir, columns=["src_pid", "dst_rid", "cqi"])
    out_path = out_dir / f"edges_directed_{idx:05d}_{ts_tag}.csv"
    df.to_csv(out_path, index=False)


# ============================== 主流程 ==============================


def main():
    args = parse_args()
    in_path = Path(args.input)
    tmp_dir = Path(args.tmp_dir)
    tmp_dir.mkdir(parents=True, exist_ok=True)

    packets = load_packets_ndjson(in_path)
    if not packets:
        print("[ERROR] 未解析到有效的 NDJSON 包。")
        return

    total = len(packets)
    print(f"[INFO] Parsed packets: {total}")
    print(f"[INFO] FPS: {args.fps}  |  DPI: {args.dpi}  |  workers: {args.workers}")
    print(f"[INFO] Expected duration ≈ {total/float(args.fps):.3f} seconds")
    print(f"[INFO] Temp frames dir: {tmp_dir}")

    # 保存选择（独立控制）
    sel_frames = parse_index_selection(args.save_frames, total)
    sel_edges = parse_index_selection(args.save_edges, total)

    save_root = Path(args.save_root)
    (save_root / "sps").mkdir(parents=True, exist_ok=True)
    if (sel_frames is None) or (len(sel_frames) > 0):
        (save_root / "frames").mkdir(parents=True, exist_ok=True)
    if (sel_edges is None) or (len(sel_edges) > 0):
        (save_root / "edges").mkdir(parents=True, exist_ok=True)

    # 全局节点与固定圆环布局
    nodes_global = collect_all_nodes(packets)
    pos = compute_circular_layout(nodes_global)

    # 预计算：时间戳（用 _ts） & 原始 SPS（写 CSV）
    sps_all_rows: List[Dict[str, Any]] = []
    ts_list: List[datetime] = []
    for idx, pkt in enumerate(packets):
        ts = pkt["_ts"]
        ts_list.append(ts)
        sps_raw = extract_sps(pkt)
        row = {"timestamp": ts.isoformat(), "packet_idx": idx}
        for k in range(8):
            v = sps_raw[k]
            row[f"ch{k}"] = 0 if v is None else v
        sps_all_rows.append(row)

    # 归一化：生成 (8, T)
    T = total
    raw_all = np.array(
        [[sps_all_rows[t][f"ch{k}"] for t in range(T)] for k in range(8)],
        dtype=np.float64,
    )
    sps_norm_all = np.zeros((8, T), dtype=np.float32)

    if args.sps_norm_mode == "fixed":
        vmin = float(args.sps_fixed_min)
        vmax = float(args.sps_fixed_max) if args.sps_fixed_max is not None else None
        if (
            vmax is None
            or not np.isfinite(vmin)
            or not np.isfinite(vmax)
            or vmax <= vmin
        ):
            print(f"[ERROR] 固定标尺不合法或缺失：vmin={vmin}, vmax={vmax}")
            return
        scale = 255.0 / (vmax - vmin)
        for idx in range(T):
            col = (raw_all[:, idx] - vmin) * scale
            col = np.clip(col, 0.0, 255.0)
            sps_norm_all[:, idx] = col.astype(np.float32)
        print(f"[INFO] SPS fixed scale: vmin={vmin}, vmax={vmax}  -> [0,255]")
    else:
        W = max(1, int(args.sps_rolling_window))
        print(f"[INFO] SPS rolling window: W={W}")
        for idx in range(T):
            lo = max(0, idx - W + 1)
            hi = idx + 1
            window_vals = raw_all[:, lo:hi]
            vmin = float(np.min(window_vals))
            vmax = float(np.max(window_vals))
            if not np.isfinite(vmin) or not np.isfinite(vmax) or vmax <= vmin:
                sps_norm_all[:, idx] = 0.0
                continue
            col = (raw_all[:, idx] - vmin) / (vmax - vmin) * 255.0
            col = np.clip(col, 0.0, 255.0)
            sps_norm_all[:, idx] = col.astype(np.float32)

    # 共享到临时 .npy（子进程 mmap 只读）
    tmp_npy = tmp_dir / "sps_norm_all.npy"
    np.save(str(tmp_npy), sps_norm_all)

    # 预计算：每帧的有向边
    edges_per_frame: List[List[Tuple[str, str, int]]] = [
        build_edges_directed(pkt) for pkt in packets
    ]

    # 参数校验与提示
    if args.edge_wvmax <= args.edge_wvmin:
        print("[WARN] edge-wvmax <= edge-wvmin，已做微调以避免除零。")
    if args.edge_vmax <= args.edge_vmin:
        print("[WARN] edge-vmax <= edge-vmin，已做微调以避免除零。")

    # 准备视频写入（MP4 → GIF 回退）
    video_path = save_root / "evolution.mp4"
    use_gif = False
    try:
        writer = imageio.get_writer(str(video_path), fps=args.fps)
        print(f"[OK] MP4 writer opened: {video_path}")
    except Exception as e:
        print(f"[WARN] 打开 MP4 失败（{e}），改用 GIF。")
        gif_path = video_path.with_suffix(".gif")
        writer = imageio.get_writer(str(gif_path), fps=args.fps)
        use_gif = True
        print(f"[OK] GIF writer opened: {gif_path}")

    # 并行渲染全部帧（输出到 RAM 磁盘的 tmp_dir）
    futures = {}
    with ProcessPoolExecutor(max_workers=args.workers) as ex:
        for idx in range(T):
            out_png = str(tmp_dir / f"frame_{idx:05d}.png")
            fut = ex.submit(
                _worker_render_one,
                idx,
                str(tmp_npy),
                T,
                edges_per_frame[idx],
                nodes_global,
                pos,
                args.dpi,
                args.sps_max_ticks,
                float(args.edge_wvmin),
                float(args.edge_wvmax),
                float(args.edge_min),
                float(args.edge_max),
                float(args.edge_vmin),
                float(args.edge_vmax),
                args.edge_cmap,
                bool(args.show_colorbar),
                bool(args.highlight_glow),
                float(args.highlight_glow_scale),
                float(args.highlight_glow_alpha),
                out_png,
            )
            futures[fut] = idx

        next_to_write = 0
        completed: Set[int] = set()
        pbar = tqdm(total=T, desc="Rendering & Writing", unit="frame", ncols=80)
        for fut in as_completed(futures):
            idx_done = fut.result()
            completed.add(idx_done)

            while next_to_write in completed:
                frame_path = tmp_dir / f"frame_{next_to_write:05d}.png"

                # 写入视频
                img = imageio.imread(str(frame_path))
                writer.append_data(img)

                # 边 CSV（独立选择）
                if save_root and should_keep(next_to_write, sel_edges):
                    write_edges_csv_for_packet(
                        ts_list[next_to_write],
                        next_to_write,
                        edges_per_frame[next_to_write],
                        save_root,
                    )

                # 帧 PNG（独立选择）
                keep_frame = save_root is not None and should_keep(
                    next_to_write, sel_frames
                )
                if keep_frame:
                    dst = save_root / "frames" / f"frame_{next_to_write:05d}.png"
                    dst.parent.mkdir(parents=True, exist_ok=True)
                    try:
                        dst.write_bytes(frame_path.read_bytes())
                    except Exception as e:
                        print(f"[WARN] 复制帧失败 idx={next_to_write}: {e}")

                # 删除临时帧
                try:
                    frame_path.unlink(missing_ok=True)
                except Exception:
                    pass

                next_to_write += 1
                pbar.update(1)
        pbar.close()

    # sps_all.csv
    if save_root:
        write_sps_all_csv(sps_all_rows, save_root)

    # 收尾
    writer.close()
    if use_gif:
        print(f"[OK] GIF 写入完成：{video_path.with_suffix('.gif')}")
    else:
        print(f"[OK] MP4 写入完成：{video_path}")

    print("Done.")
    mode_frames = (
        "ALL"
        if sel_frames is None
        else ("NONE" if len(sel_frames) == 0 else f"indices={sorted(sel_frames)}")
    )
    mode_edges = (
        "ALL"
        if sel_edges is None
        else ("NONE" if len(sel_edges) == 0 else f"indices={sorted(sel_edges)}")
    )
    print(f"- Save root: {save_root}")
    print(f"- SPS CSV    : {save_root / 'sps' / 'sps_all.csv'}")
    print(
        f"- Save frames: {mode_frames}"
        + (
            f"  -> {save_root / 'frames'}"
            if (sel_frames is None or len(sel_frames) > 0)
            else ""
        )
    )
    print(
        f"- Save edges : {mode_edges}"
        + (
            f"   -> {save_root / 'edges'}"
            if (sel_edges is None or len(sel_edges) > 0)
            else ""
        )
    )
    print(f"- Video file: {video_path}（若 MP4 打开失败则已生成同名 .gif）")

    shutil.rmtree(tmp_dir, ignore_errors=True)
    print(f"- Temp dir (已清理): {tmp_dir}")


if __name__ == "__main__":
    main()
