# NeoDesk

NeoDesk is an Indian markets active-trading terminal and options-intelligence platform. It combines a Next.js workstation, a FastAPI backend, Kotak Neo integration, paper trading, portfolio risk controls, derivatives analytics, and read-only AI specialists exposed through MCP.

The platform is designed for research, education, and controlled paper trading. It defaults to a simulated ₹1,00,000 account and keeps AI agents away from order execution.

## What it includes

- NSE/BSE instrument search across equities, ETFs, indices, futures, and options
- Live Kotak Neo quote and account integration when configured
- Paper trading with cash reservations, FIFO matching, positions, orders, and P&L
- Active trader workspace with watchlists, charts, order tickets, and square-off actions
- Options chain exploration, payoff modelling, strategy analysis, scanners, and backtests
- Portfolio analytics covering returns, cash flows, attribution, drawdown, and fees
- Portfolio-risk checks for concentration, expiry, margin, loss limits, and stale data
- Configurable order limits, daily-loss controls, and a kill switch
- Options and portfolio copilot powered by Agno and FastMCP
- Multi-user authentication and owner-scoped SQLite persistence
- Immutable audit records for reports, artifacts, risk revisions, and backtests

## AI specialist agents

NeoDesk routes read-only questions to bounded specialists:

| Specialist | Purpose |
| --- | --- |
| Options agent | Option-chain snapshots, PCR, OI, volume, premiums, volatility, and strategy context |
| Portfolio agent | Holdings, positions, cash, orders, returns, attribution, and portfolio summaries |
| Portfolio-risk agent | Concentration, expiry, margin, loss, stress, and policy evaluation |
| Strategy/report agents | Explain saved strategy, scanner, alert, and backtest reports |

Agents receive only the evidence and MCP tools required for the current request. Responses must cite the captured snapshot or report evidence. Agents are advisory and read-only: they cannot place, cancel, or modify orders.

## Architecture

```mermaid
flowchart LR
    UI[Next.js workstation] --> API[FastAPI API]
    API --> Services[Market, trading, options, portfolio, risk]
    Services --> DB[(SQLite WAL)]
    Services --> Broker[Kotak Neo adapter]
    API --> MCP[Private FastMCP tools]
    MCP --> Agents[Bounded Agno specialists]
```

The default local stack is Next.js, React, TypeScript, Tailwind CSS, Zustand, Lightweight Charts, Python, FastAPI, Pydantic, Uvicorn, SQLite, Kotak Neo API v3, Agno, and FastMCP.

## Project layout

```text
neo-trading-terminal/
├── frontend/       Next.js application and trading workspace
├── backend/        FastAPI application, trading engines, agents, and tests
├── docs/           Architecture, deployment, options, and data guides
├── data/           Local development data and SQLite persistence
├── Dockerfile      Container build for deployment
└── run-local.ps1   Windows launcher
```

## Quickstart on Windows

From `neo-trading-terminal`:

```powershell
.\run-local.ps1
```

Open [http://127.0.0.1:8000](http://127.0.0.1:8000). After the first successful build, use `.\run-local.ps1 -SkipBuild` for faster starts.

### Manual installation

Requirements: Python 3.12+ and Node.js 24+.

```powershell
cd neo-trading-terminal\frontend
npm ci

cd ..\backend
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt

cd ..
.\run-local.ps1
```

## Configuration

Copy `neo-trading-terminal/.env.example` to `.env`:

```ini
ENVIRONMENT=development
PAPER_STARTING_BALANCE=100000
TRADING_MODE=paper
LIVE_TRADING_ENABLED=false
MARKET_DATA_SOURCE=sample

# Optional Kotak Neo integration
KOTAK_CONSUMER_KEY=
KOTAK_UCC=
KOTAK_MOBILE_NUMBER=
KOTAK_ENVIRONMENT=prod

# Optional AI providers
GEMINI_API_KEY=
OPENAI_API_KEY=
OPTIONS_AGENT_PROVIDER=gemini
OPTIONS_AGENT_ENABLED=true
OPTIONS_MCP_PORT=8766
```

Keep `MARKET_DATA_SOURCE=sample` for a safe demo. Sample prices are deterministic and synthetic. Configure Kotak Neo privately when broker data is required.

## Safety and data boundaries

- Paper trading is enabled by default with virtual funds.
- Real-money execution requires an authenticated broker session and explicit live-trading configuration.
- AI agents have no order-placement or cancellation tools.
- MPIN and TOTP are ephemeral and are not persisted to SQLite or logs.
- Broker credentials must never be committed or exposed through `NEXT_PUBLIC_*` variables.
- Missing account history or market data is reported as unavailable instead of being invented.
- Options, futures, leverage, margin, expiry, and physical-delivery risks require review before real-world use.

## Testing

```powershell
cd neo-trading-terminal\backend
$env:PYTHONPATH = "."
.\.venv\Scripts\python.exe -m pytest tests -q

cd ..\frontend
npm run lint
npm run build
```

Offline agent evaluation suites are available from the backend package for options, portfolio, portfolio-risk, and platform contracts.

## Documentation

- [Options agent and MCP harness](neo-trading-terminal/docs/OPTIONS_AGENT.md)
- [Options workspace and data platform](neo-trading-terminal/docs/OPTIONS_PLATFORM.md)
- [Market data and chart integrations](neo-trading-terminal/docs/DATA_AND_TRADINGVIEW.md)
- [Render deployment](neo-trading-terminal/docs/DEPLOY_RENDER.md)

## License

This project is licensed under the MIT License. See [LICENSE](LICENSE).
