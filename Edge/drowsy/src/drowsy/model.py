from __future__ import annotations

"""2단계: 시퀀스 분류 모델 (GRU 기본, LSTM으로 config 스위치 가능)."""

import torch
import torch.nn as nn


class SequenceClassifier(nn.Module):
    def __init__(self, input_size: int, hidden_size: int, num_layers: int,
                 num_classes: int, dropout: float = 0.3, rnn_type: str = "gru"):
        super().__init__()
        rnn_type = rnn_type.lower()
        rnn_cls = {"gru": nn.GRU, "lstm": nn.LSTM}.get(rnn_type)
        if rnn_cls is None:
            raise ValueError(f"지원하지 않는 rnn_type: {rnn_type} (gru 또는 lstm만 가능)")

        # 입력 정규화 통계(train set에서 계산, set_normalization으로 채움). state_dict에 함께
        # 저장/로드되고 ONNX export 시에도 그래프에 상수로 포함되어 별도 전처리가 필요 없다.
        self.register_buffer("feat_mean", torch.zeros(input_size))
        self.register_buffer("feat_std", torch.ones(input_size))

        self.rnn = rnn_cls(
            input_size=input_size,
            hidden_size=hidden_size,
            num_layers=num_layers,
            batch_first=True,
            dropout=dropout if num_layers > 1 else 0.0,
        )
        self.head = nn.Sequential(
            nn.Linear(hidden_size, hidden_size // 2),
            nn.ReLU(),
            nn.Dropout(dropout),
            nn.Linear(hidden_size // 2, num_classes),
        )

    def set_normalization(self, mean: torch.Tensor, std: torch.Tensor, eps: float = 1e-6):
        self.feat_mean.copy_(mean)
        self.feat_std.copy_(std.clamp_min(eps))

    def forward(self, x: torch.Tensor) -> torch.Tensor:
        # x: (batch, seq_len, input_size)
        x = (x - self.feat_mean) / self.feat_std
        out, _ = self.rnn(x)
        last = out[:, -1, :]  # 마지막 타임스텝의 hidden state 사용
        return self.head(last)


def build_model(cfg: dict) -> SequenceClassifier:
    m = cfg["model"]
    return SequenceClassifier(
        input_size=m["input_size"],
        hidden_size=m["hidden_size"],
        num_layers=m["num_layers"],
        num_classes=m["num_classes"],
        dropout=m["dropout"],
        rnn_type=m["type"],
    )
