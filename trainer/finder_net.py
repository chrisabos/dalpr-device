"""The camera's plate finder (YOLOv9-tiny, from open-image-models, MIT) as a PyTorch network.

It is built to match the ONNX file the camera runs, tensor for tensor. So training starts from what the
camera already knows, and the result goes back into a copy of the same file (``save``): the camera runs it the
same way and at the same speed.
"""
from __future__ import annotations

import math

import torch
import torch.nn.functional as F
from torch import nn

REG = 16                 # each box side is a spread over 16 distances
STRIDES = (8, 16, 32)


class Conv(nn.Module):
    def __init__(self, a, b, k=1, s=1, g=1):
        super().__init__()
        self.conv = nn.Conv2d(a, b, k, s, k // 2, groups=g)

    def forward(self, x):
        return F.silu(self.conv(x))


class ELAN1(nn.Module):
    def __init__(self, a, b, c, d):
        super().__init__()
        self.cv1, self.cv2, self.cv3 = Conv(a, c), Conv(c // 2, d, 3), Conv(d, d, 3)
        self.cv4 = Conv(c + 2 * d, b)

    def forward(self, x):
        y = list(self.cv1(x).chunk(2, 1))
        y.append(self.cv2(y[-1]))
        y.append(self.cv3(y[-1]))
        return self.cv4(torch.cat(y, 1))


class AConv(nn.Module):
    def __init__(self, a, b):
        super().__init__()
        self.cv1 = Conv(a, b, 3, 2)

    def forward(self, x):
        return self.cv1(F.avg_pool2d(x, 2, 1, 0))


class Bottleneck(nn.Module):
    def __init__(self, c):
        super().__init__()
        self.cv1, self.cv2 = Conv(c, c, 3), Conv(c, c, 3)

    def forward(self, x):
        return x + self.cv2(self.cv1(x))


class CSP(nn.Module):
    def __init__(self, a, b, n=3):
        super().__init__()
        self.cv1, self.cv2, self.cv3 = Conv(a, b // 2), Conv(a, b // 2), Conv(b, b)
        self.m = nn.Sequential(*(Bottleneck(b // 2) for _ in range(n)))

    def forward(self, x):
        return self.cv3(torch.cat((self.m(self.cv1(x)), self.cv2(x)), 1))


class ELAN4(nn.Module):
    def __init__(self, a, b):
        super().__init__()
        c = b // 2
        self.cv1 = Conv(a, b)
        self.cv2 = nn.Sequential(CSP(c, c), Conv(c, c, 3))
        self.cv3 = nn.Sequential(CSP(c, c), Conv(c, c, 3))
        self.cv4 = Conv(2 * b, b)

    def forward(self, x):
        y = list(self.cv1(x).chunk(2, 1))
        y.append(self.cv2(y[-1]))
        y.append(self.cv3(y[-1]))
        return self.cv4(torch.cat(y, 1))


class SPP(nn.Module):
    def __init__(self, a, b):
        super().__init__()
        self.cv1, self.cv5 = Conv(a, b // 2), Conv(2 * b, b)

    def forward(self, x):
        y = [self.cv1(x)]
        for _ in range(3):
            y.append(F.max_pool2d(y[-1], 5, 1, 2))
        return self.cv5(torch.cat(y, 1))


class Head(nn.Module):
    def __init__(self, chs):
        super().__init__()
        self.cv2 = nn.ModuleList(nn.Sequential(Conv(c, 64, 3), Conv(64, 64, 3, g=4), nn.Conv2d(64, 4 * REG, 1, groups=4))
                                 for c in chs)
        self.cv3 = nn.ModuleList(nn.Sequential(Conv(c, chs[0], 3), Conv(chs[0], chs[0], 3), nn.Conv2d(chs[0], 1, 1))
                                 for c in chs)

    def forward(self, feats):
        """(box distances [B, N, 4, REG], plate scores before the sigmoid [B, N])"""
        reg = [cv(f).flatten(2) for cv, f in zip(self.cv2, feats)]
        cls = [cv(f).flatten(2) for cv, f in zip(self.cv3, feats)]
        b = feats[0].shape[0]
        return torch.cat(reg, 2).view(b, 4, REG, -1).permute(0, 3, 1, 2), torch.cat(cls, 2)[:, 0]


class Finder(nn.Module):
    def __init__(self):
        super().__init__()
        up, same = nn.Upsample(scale_factor=2), nn.Identity()
        self.model = nn.ModuleList([
            Conv(3, 16, 3, 2), Conv(16, 32, 3, 2), ELAN1(32, 32, 32, 16),
            AConv(32, 64), ELAN4(64, 64), AConv(64, 96), ELAN4(96, 96), AConv(96, 128), ELAN4(128, 128),
            SPP(128, 128), up, same, ELAN4(224, 96), up, same, ELAN4(160, 64),
            AConv(64, 48), same, ELAN4(144, 96), AConv(96, 64), same, ELAN4(192, 128),
            Head((64, 96, 128))])

    def forward(self, x):
        m = self.model
        x = m[2](m[1](m[0](x)))
        p3 = m[4](m[3](x))
        p4 = m[6](m[5](p3))
        p5 = m[9](m[8](m[7](p4)))
        n4 = m[12](torch.cat((m[10](p5), p4), 1))
        n3 = m[15](torch.cat((m[13](n4), p3), 1))
        n4 = m[18](torch.cat((m[16](n3), n4), 1))
        n5 = m[21](torch.cat((m[19](n4), p5), 1))
        return m[22]((n3, n4, n5))


def anchors(size: int, device=None) -> tuple[torch.Tensor, torch.Tensor]:
    """Centre of every place the network looks at [N, 2], in input pixels, and its stride [N]."""
    pts, st = [], []
    for s in STRIDES:
        c = (torch.arange(size // s, device=device, dtype=torch.float32) + 0.5) * s
        y, x = torch.meshgrid(c, c, indexing="ij")
        pts.append(torch.stack((x, y), -1).view(-1, 2))
        st.append(torch.full((len(c) ** 2,), float(s), device=device))
    return torch.cat(pts), torch.cat(st)


def decode(reg, pts, strides):
    """Box distances -> corners [B, N, 4] in input pixels."""
    d = (reg.softmax(-1) @ torch.arange(REG, dtype=reg.dtype, device=reg.device)) * strides[:, None]
    return torch.cat((pts - d[..., :2], pts + d[..., 2:]), -1)


def _tensors(model) -> dict:
    return {i.name: i for i in model.graph.initializer if i.name.startswith("model.model.") and ".dfl." not in i.name}


def load(path) -> tuple[Finder, int]:
    """The network with the weights of the ONNX file, and its input size."""
    import onnx
    from onnx import numpy_helper

    m = onnx.load(str(path))
    state = {n[len("model."):]: torch.from_numpy(numpy_helper.to_array(i).copy()) for n, i in _tensors(m).items()}
    net = Finder()
    net.load_state_dict(state)  # strict: raises if this isn't the network we expect
    return net, m.graph.input[0].type.tensor_type.shape.dim[-1].dim_value


def save(net: Finder, like, out) -> None:
    """Write a copy of the ONNX file ``like`` that holds the weights of ``net``."""
    import onnx
    from onnx import numpy_helper

    m = onnx.load(str(like))
    state = net.state_dict()
    for name, i in _tensors(m).items():
        i.CopyFrom(numpy_helper.from_array(state[name[len("model."):]].detach().cpu().float().numpy(), name))
    onnx.checker.check_model(m)
    onnx.save(m, str(out))


# ---------------------------------------------------------------- loss

def _ciou(a, b, eps=1e-7):
    """Complete IoU of matching boxes: overlap, minus a penalty for centre distance and shape."""
    w1, h1, w2, h2 = a[..., 2] - a[..., 0], a[..., 3] - a[..., 1], b[..., 2] - b[..., 0], b[..., 3] - b[..., 1]
    iw = (torch.minimum(a[..., 2], b[..., 2]) - torch.maximum(a[..., 0], b[..., 0])).clamp(0)
    ih = (torch.minimum(a[..., 3], b[..., 3]) - torch.maximum(a[..., 1], b[..., 1])).clamp(0)
    inter = iw * ih
    iou = inter / (w1 * h1 + w2 * h2 - inter + eps)
    cw = torch.maximum(a[..., 2], b[..., 2]) - torch.minimum(a[..., 0], b[..., 0])
    ch = torch.maximum(a[..., 3], b[..., 3]) - torch.minimum(a[..., 1], b[..., 1])
    rho = ((a[..., 0] + a[..., 2] - b[..., 0] - b[..., 2]) ** 2 + (a[..., 1] + a[..., 3] - b[..., 1] - b[..., 3]) ** 2) / 4
    v = 4 / math.pi ** 2 * (torch.atan(w2 / (h2 + eps)) - torch.atan(w1 / (h1 + eps))) ** 2
    with torch.no_grad():
        alpha = v / (v - iou + 1 + eps)
    return iou - rho / (cw ** 2 + ch ** 2 + eps) - v * alpha


@torch.no_grad()
def _assign(scores, boxes, pts, gt, topk=10, alpha=0.5, beta=6.0):
    """Which places should find which plate (task-aligned assignment), for one picture.

    Returns (index of the plate per place or -1, how good the match is, 0..1)."""
    n = len(pts)
    which, quality = torch.full((n,), -1, dtype=torch.long, device=pts.device), torch.zeros(n, device=pts.device)
    if not len(gt):
        return which, quality
    inside = torch.cat((pts[None] - gt[:, None, :2], gt[:, None, 2:] - pts[None]), -1).amin(-1) > 0  # [G, N]
    # A plate smaller than the grid may hold no place at all: give it the nearest one.
    empty = ~inside.any(1)
    if empty.any():
        centre = (gt[empty, :2] + gt[empty, 2:]) / 2
        inside[empty.nonzero()[:, 0], torch.cdist(centre, pts).argmin(1)] = True
    overlap = _ciou(gt[:, None].expand(-1, n, -1), boxes[None].expand(len(gt), -1, -1)).clamp(0) * inside
    # The small extra keeps a plate the network has no idea of yet (no overlap at all) from being skipped: those
    # are the ones it needs to learn.
    metric = (scores[None] ** alpha * overlap ** beta + 1e-6) * inside
    k = min(topk, n)
    top = metric.topk(k, 1)
    chosen = torch.zeros_like(inside).scatter_(1, top.indices, True) & inside
    several = chosen.sum(0) > 1
    if several.any():  # a place can find one plate only: the one it overlaps most
        best = overlap[:, several].argmax(0)
        chosen[:, several] = F.one_hot(best, len(gt)).T.bool()
    metric = metric * chosen
    norm = metric / (metric.amax(1, keepdim=True) + 1e-9) * (overlap * chosen).amax(1, keepdim=True).clamp(min=0.3)
    hit = chosen.any(0)
    which[hit] = chosen[:, hit].float().argmax(0)
    quality[hit] = norm[:, hit].amax(0)
    return which, quality


def loss(reg, cls, targets, pts, strides):
    """``targets``: per picture (plates [G, 4], places to leave out [I, 4]), corners in input pixels.

    Nothing is learned from places inside the second list: plates a person couldn't read, where neither
    finding nor missing one is a mistake."""
    boxes = decode(reg.float(), pts, strides)
    cls = cls.float()
    total_q, box_l, dfl_l, cls_l = cls.new_zeros(()), 0.0, 0.0, 0.0
    for b, (gt, skip) in enumerate(targets):
        which, q = _assign(cls[b].sigmoid(), boxes[b], pts, gt)
        weight = torch.ones_like(q)
        if len(skip):
            pad = 2.0
            in_skip = ((pts[None] > skip[:, None, :2] - pad) & (pts[None] < skip[:, None, 2:] + pad)).all(-1).any(0)
            weight[in_skip & (which < 0)] = 0
        cls_l = cls_l + (F.binary_cross_entropy_with_logits(cls[b], q, reduction="none") * weight).sum()
        total_q = total_q + q.sum()
        hit = which >= 0
        if hit.any():
            want = gt[which[hit]]
            box_l = box_l + ((1 - _ciou(boxes[b][hit], want)) * q[hit]).sum()
            d = torch.cat((pts[hit] - want[:, :2], want[:, 2:] - pts[hit]), -1) / strides[hit, None]
            d = d.clamp(0, REG - 1.01)
            lo = d.long()
            logp = reg[b][hit].float().log_softmax(-1)
            dfl = -(logp.gather(-1, lo[..., None])[..., 0] * (lo + 1 - d)
                    + logp.gather(-1, (lo + 1)[..., None])[..., 0] * (d - lo))
            dfl_l = dfl_l + (dfl.mean(-1) * q[hit]).sum()
    n = total_q.clamp(min=1.0)
    return (7.5 * box_l + 1.5 * dfl_l + 0.5 * cls_l) / n
