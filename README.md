# Metro Munchies

Metro Munchies is a 2D NYC food-truck sim built with Pygame. You run a mobile kitchen through a full day of business: choose where to park, negotiate with suppliers, stock your truck, cook through the rush, and haggle with customers before their patience runs out.

## Features

- Pick a location on a stylized NYC map, with neighborhoods and traffic affecting the day.
- Haggle with suppliers over cost, quantity, and risk before service begins.
- Walk the chef between kitchen stations to gather ingredients and prepare orders.
- Negotiate prices with customers while balancing profit, patience, and reputation.
- Play through a daily loop with summaries, progression pressure, and end-state feedback.
- Uses generated pixel art and JSON content data for trucks, recipes, customers, suppliers, locations, and traffic.

## Quick Start

Requires Python 3.10+ and a display for running the game window.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python game/main.py
```

On Windows PowerShell:

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
python game\main.py
```

## How To Play

Each day has three main phases:

1. **Choose a location.** Pick a place to park the truck. Location, neighborhood, and traffic conditions influence the customers and pressure you face.
2. **Stock the truck.** Negotiate with suppliers to buy the ingredients you need without overspending or taking on too much sourcing risk.
3. **Serve customers.** Move around the truck, prepare orders at the right stations, and negotiate sale prices before customers walk away.

The goal is to survive the day with strong sales, enough inventory discipline, and a reputation that keeps the business moving.

## Testing

The automated tests run headless and do not need a display:

```bash
pytest game/
```

To run one focused test file:

```bash
pytest game/tests/test_service_logic.py
```

## Project Layout

- `game/main.py` - game entry point.
- `game/scenes/` - title, location, supply, service, summary, settings, and end scenes.
- `game/engine/` - small generic Pygame engine with scenes, ECS-style entities/components, systems, assets, input, audio, and rendering.
- `game/*.py` - game-specific state, negotiation, content loading, traffic, service logic, UI, and map helpers.
- `content/*.json` - data for recipes, ingredients, customers, suppliers, trucks, locations, neighborhoods, and traffic.
- `game/assets/` - generated game art and sprite tooling.
- `pixelart_mcp/` - helper package used by the sprite generator.
- `docs/` - architecture, design, and traffic model notes.

## Notes For Evaluators

- `python game/main.py` is the intended way to launch the game.
- The game requires a graphical display because it opens a Pygame window.
- Tests are useful for checking core logic without launching the window.
- The main design documents are `docs/DESIGN.md`, `docs/ARCHITECTURE.md`, and `docs/TRAFFIC_MODEL.md`.
