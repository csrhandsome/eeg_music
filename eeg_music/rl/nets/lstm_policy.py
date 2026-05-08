from __future__ import annotations

from dataclasses import dataclass
from typing import Tuple

import torch
from torch import nn


@dataclass
class LstmConfig:
    state_dim: int
    action_dim: int = 2
    hidden_size: int = 128
    num_layers: int = 1
    log_std_min: float = -5.0
    log_std_max: float = 2.0


class LstmActor(nn.Module):
    def __init__(self, config: LstmConfig) -> None:
        super().__init__()
        self.config = config
        self.lstm = nn.LSTM(
            input_size=config.state_dim,
            hidden_size=config.hidden_size,
            num_layers=config.num_layers,
            batch_first=True,
        )
        self.mu = nn.Linear(config.hidden_size, config.action_dim)
        self.log_std = nn.Linear(config.hidden_size, config.action_dim)

    def forward(
        self,
        obs: torch.Tensor,
        hidden: Tuple[torch.Tensor, torch.Tensor] | None = None,
        return_sequence: bool = False,
    ) -> tuple[torch.Tensor, torch.Tensor, Tuple[torch.Tensor, torch.Tensor]]:
        output, hidden = self.lstm(obs, hidden)
        if not return_sequence:
            output = output[:, -1, :]
        mu = torch.tanh(self.mu(output))
        log_std = self.log_std(output).clamp(
            self.config.log_std_min, self.config.log_std_max
        )
        std = torch.exp(log_std)
        return mu, std, hidden


class LstmCritic(nn.Module):
    def __init__(self, config: LstmConfig) -> None:
        super().__init__()
        self.lstm = nn.LSTM(
            input_size=config.state_dim,
            hidden_size=config.hidden_size,
            num_layers=config.num_layers,
            batch_first=True,
        )
        self.value = nn.Linear(config.hidden_size, 1)

    def forward(
        self,
        obs: torch.Tensor,
        hidden: Tuple[torch.Tensor, torch.Tensor] | None = None,
        return_sequence: bool = False,
    ) -> tuple[torch.Tensor, Tuple[torch.Tensor, torch.Tensor]]:
        output, hidden = self.lstm(obs, hidden)
        if not return_sequence:
            output = output[:, -1, :]
        value = self.value(output)
        return value, hidden


def init_hidden(
    batch_size: int, config: LstmConfig, device: torch.device | None = None
) -> tuple[torch.Tensor, torch.Tensor]:
    device = device or torch.device("cpu")
    h0 = torch.zeros(config.num_layers, batch_size, config.hidden_size, device=device)
    c0 = torch.zeros(config.num_layers, batch_size, config.hidden_size, device=device)
    return h0, c0
