from __future__ import annotations

"""윈도우 시퀀스(.npz) 목록을 읽는 PyTorch Dataset.

기대하는 데이터 레이아웃 (extract_features.py가 생성):
    data/processed/<split>/<window_id>.npz   # keys: "features" (T,F) float32, "label" (스칼라 int)
    data/splits/{train,val}.csv               # 컬럼: window_path,label
"""

import csv
from pathlib import Path

import numpy as np
import torch
from torch.utils.data import Dataset


class WindowSequenceDataset(Dataset):
    def __init__(self, split_csv: str | Path):
        split_csv = Path(split_csv)
        self.rows: list[tuple[Path, int]] = []
        with open(split_csv, "r", encoding="utf-8", newline="") as f:
            reader = csv.DictReader(f)
            for row in reader:
                self.rows.append((Path(row["window_path"]), int(row["label"])))

    def __len__(self) -> int:
        return len(self.rows)

    def __getitem__(self, idx: int):
        path, label = self.rows[idx]
        arr = np.load(path)
        features = arr["features"].astype(np.float32)
        return torch.from_numpy(features), torch.tensor(label, dtype=torch.long)
