# Sargazo — Predictor Costero Global

Aplicación full-stack para detectar balsas de sargazo pelágico mediante imágenes satelitales **Sentinel-2 L2A** y predecir su deriva superficial a **5 días (`120h`)** hacia cualquier tramo de costa del mundo.

El usuario selecciona dos puntos (`A → B`) sobre cualquier costa del mapa, y el backend resuelve automáticamente la línea de costa real, busca la pasada satelital óptima sobre la vista visible (`viewport_bbox`), detecta manchas con un pipeline espectral de **11 bandas** y ejecuta una simulación Lagrangiana **RK2 Monte Carlo** acoplada a corrientes oceánicas, viento y deriva de Stokes.

## Características principales

- **Cobertura costera automática y global:**
  - Resolución bajo demanda mediante **OpenStreetMap Overpass API** (`natural=coastline`, precisión ~5–10 m) con rotación entre múltiples mirrors y poligonización dirigida que distingue tierra, islas aisladas y lagunas costeras.
  - Caché persistente **SQLite** por celdas de `0.5° × 0.5°` (TTL de 30 días) y respaldo offline global con **Natural Earth 1:10m**.
  - Proyección **UTM dinámica** según la ubicación (`EPSG:326xx` / `EPSG:327xx`, con respaldo polar `EPSG:3413`/`EPSG:3031`).
  - La línea de costa base permanece oculta en la interfaz; tras ejecutar una predicción solo se muestran el tramo `A → B`, el corredor objetivo, las manchas detectadas, las trayectorias y los puntos de impacto.
- **Detector satelital Sentinel-2 L2A de 11 bandas:**
  - Consulta multi-tile en **AWS Earth Search** con fallback automático a **Microsoft Planetary Computer**.
  - Lectura paralela (`ThreadPoolExecutor`) sobre grilla de referencia `B8A` (`20 m`): `B02`, `B03`, `B04`, `B08` (`Resampling.average`) y `B05`, `B06`, `B07`, `B11`, `B12`, `SCL` (`Resampling.nearest`).
  - Conversión de reflectancia compatible con Processing Baseline `04.00+`.
  - **Doble FAI + Red-Edge + candado anti-paralaje:**
    - Máscara de nubes/glint: `SCL ∈ {0,1,2,3,7,8,9,10}`, `blue > 0.085`, `swir16 > 0.085`, `swir22 > 0.055`, dilatación espacial de `10 px` (`200 m`) y exclusión costera de `600 m`.
    - `fai_8a_rel > 0.030` (`865 nm`) y `fai_08_rel > 0.024` (`842 nm`), `|fai_8a_rel - fai_08_rel| < 0.025`, consistencia mutua `nir_08 / nir_8a > 0.70`, saltos Red-Edge `(B06 - B04) > 0.008` y `(B07 - B05) > 0.008`, `swir22 <= swir16 + 0.008`, `(nir_8a - swir16) > 0.015`, `(nir - red) > 0.012` y `nir_8a > 0.85 * green`.
    - Histéresis por clúster 8-conectado: `>= 4 px`, `fai_8a_max >= 0.065`, `fai_08_max >= 0.055` y `nir_red_max >= 0.050`.
- **Física oceanográfica 2D y simulador RK2:**
  - Malla 2D espacio-temporal con **Open-Meteo Marine** + **Forecast/Archive** (soporte opcional para **Copernicus Marine CMEMS**): corriente superficial + `1.5%` arrastre de viento (`ALPHA_VIENTO=0.015`) + deriva de Stokes en aguas profundas.
  - Interpolación trilineal estricta sin extrapolación (`bounds_error=False, fill_value=0.0` + `np.clip`).
  - Simulación **RK2 Monte Carlo** a `120h` (`dt=1800 s`, `K=12 m²/s`) priorizando las `40` balsas más cercanas al corredor + las de mayor área hasta `100`.
  - Detención estricta de partículas y trazos en la línea de costa terrestre para evitar cruces por tierra firme.
  - Clasificación operativa (`LIMPIO`, `BAJO`, `MEDIO`, `ALTO`), modos `corridor_impact` (enfoque en impactos con botón *"Ver toda la pantalla"*) y `viewport_drift` (deriva general de todas las manchas visibles), ETAs en **UTC** formateadas en la hora local del navegador y descarga en **GeoJSON** y **boletín JSON** (`allow_nan=False`).
- **Interfaz web responsiva:**
  - **Next.js 15 + React + Tailwind CSS + MapLibre GL JS** con vista inicial global amplia, mapa base claro/satélite, pines `A`/`B` arrastrables, popups por balsa y diseño *map-first* en móvil (`bottom dock` + `bottom sheet` deslizable).

## Arquitectura

```mermaid
flowchart LR
    UI["Frontend (Next.js + MapLibre GL)"] -->|POST /api/v1/predictions| API["FastAPI REST API"]
    API --> COAST["GlobalCoastlineProvider (OSM Overpass + SQLite + Natural Earth)"]
    API --> SAT["SatelliteIngestor (Sentinel-2 L2A · 11 bandas)"]
    API --> OCEAN["OpenMeteoOceanClient (+ CMEMS opcional)"]
    COAST --> SIM["Simulador RK2 Monte Carlo"]
    SAT --> SIM
    OCEAN --> SIM
    SIM --> STORE["JobStore (SQLite + GeoJSON estricto)"]
    UI -->|"Polling GET /api/v1/predictions/{job_id}"| API
```

## Estructura del proyecto

```text
.
├── backend/
│   ├── app/
│   │   ├── api/routes.py            # Endpoints REST v1
│   │   ├── core/
│   │   │   ├── geo.py               # UTM dinámico y distancia Haversine
│   │   │   ├── coastline_provider.py# Overpass + caché SQLite + Natural Earth 10m
│   │   │   ├── coastline.py         # Snapping A→B, corredor 800 m y AOI dinámico
│   │   │   ├── satellite.py         # Ingesta STAC 11 bandas y detector doble FAI
│   │   │   ├── ocean_field.py       # Campo oceánico 2D sin extrapolación
│   │   │   └── simulator.py         # Simulador Lagrangiano RK2 Monte Carlo
│   │   ├── data/                    # Respaldo Natural Earth 10m y costa RD local
│   │   ├── schemas/prediction.py    # Contratos Pydantic v2
│   │   ├── services/jobs.py         # Orquestador asíncrono y persistencia SQLite
│   │   ├── config.py                # Configuración y constantes científicas
│   │   └── main.py                  # Entrada FastAPI + StrictJSONResponse
│   ├── tests/unit/                  # 80 pruebas unitarias (pytest)
│   ├── .env.example
│   └── requirements.txt
├── frontend/
│   ├── src/
│   │   ├── app/                     # Layout y página principal (desktop/móvil)
│   │   ├── components/              # MapSelector, ControlPanel, ResultsDrawer, Dock/Sheet
│   │   ├── hooks/useIsMobile.ts
│   │   ├── lib/api.ts
│   │   ├── types/prediction.ts
│   │   └── __tests__/               # 9 pruebas de componentes (Vitest)
│   ├── next.config.ts
│   ├── .env.example
│   └── package.json
├── docs/                            # Especificaciones (PRD/SDD/TDD) y notebook base
├── dev.sh                           # Arranque unificado backend + frontend
└── AGENT.md                         # Guardrails y contrato técnico del proyecto
```

## Requisitos previos

- **Python** `3.12+`
- **Node.js** `20+` y `npm`
- Conexión a internet para consultar STAC (Sentinel-2 L2A), Open-Meteo y OpenStreetMap Overpass API (las celdas costeras consultadas quedan cacheadas localmente en SQLite).

## Instalación y ejecución

### 1. Clonar el repositorio

```bash
git clone https://github.com/Briamco/sargassum.git
cd sargassum
```

### 2. Configurar el backend

```bash
python3 -m venv backend/.venv
backend/.venv/bin/pip install --upgrade pip
backend/.venv/bin/pip install -r backend/requirements.txt
cp backend/.env.example backend/.env
```

### 3. Configurar el frontend

```bash
cd frontend
npm install
cp .env.example .env
cd ..
```

### 4. Arrancar ambos servicios con un solo comando

```bash
./dev.sh
```

Por defecto queda disponible en:
- **Frontend:** `http://localhost:3100`
- **Backend API:** `http://localhost:8000` (Swagger UI en `http://localhost:8000/docs`, salud en `http://localhost:8000/health`)

## Variables de entorno

### Backend (`backend/.env`)

| Variable | Descripción | Valor por defecto |
| --- | --- | --- |
| `SARGAZO_CORS_ORIGINS` | Lista JSON de orígenes CORS permitidos | `["http://localhost:3100", ...]` |
| `SARGAZO_MAX_CLOUD_COVER_PCT` | Límite de nubosidad STAC | `35.0` |
| `SARGAZO_DEFAULT_REALTIME_DAYS` | Ventana UTC automática si se omite `date_range` | `7` |
| `SARGAZO_OVERPASS_TIMEOUT_S` | Timeout por mirror Overpass (s) | `20.0` |
| `SARGAZO_CMEMS_USERNAME` / `SARGAZO_CMEMS_PASSWORD` | Credenciales opcionales de Copernicus Marine | *(vacío)* |
| `BACKEND_HOST` / `BACKEND_PORT` | Host y puerto usados por `./dev.sh` | `0.0.0.0` / `8000` |

### Frontend (`frontend/.env`)

| Variable | Descripción | Valor por defecto |
| --- | --- | --- |
| `NEXT_PUBLIC_API_URL` | URL base del backend FastAPI | `http://localhost:8000` |
| `FRONTEND_HOST` / `FRONTEND_PORT` | Host y puerto usados por `./dev.sh` | `0.0.0.0` / `3100` |
| `NEXT_ALLOWED_DEV_ORIGINS` | Orígenes extra permitidos en `next dev` (lista separada por coma) | *(vacío)* |

## API REST v1

| Método | Ruta | Descripción |
| --- | --- | --- |
| `GET` | `/health` | Estado de salud del backend |
| `POST` | `/api/v1/predictions` | Valida el tramo `A → B` y encola la predicción (`202 Accepted`) |
| `GET` | `/api/v1/predictions/{job_id}` | Consulta estado, resumen operativo y GeoJSON (`allow_nan=False`) |
| `GET` | `/api/v1/coastline` | Endpoint auxiliar/compatibilidad de costa (acepta `min_lon`, `min_lat`, `max_lon`, `max_lat`) |

Ejemplo de solicitud:

```bash
curl -X POST http://localhost:8000/api/v1/predictions \
  -H "Content-Type: application/json" \
  -d '{
    "point_a": { "lat": 21.08, "lon": -86.77 },
    "point_b": { "lat": 21.13, "lon": -86.75 },
    "viewport_bbox": {
      "min_lon": -87.05,
      "min_lat": 20.90,
      "max_lon": -86.45,
      "max_lat": 21.35
    },
    "date_range": {
      "start_date": "2026-07-15",
      "end_date": "2026-07-22"
    }
  }'
```

Si se omite `date_range`, el sistema busca automáticamente la mejor pasada Sentinel-2 de los últimos 7 días UTC.

## Pruebas automatizadas

```bash
# Backend (80 pruebas unitarias offline: costa global, UTM, 11 bandas FAI, física 2D, RK2, API)
backend/.venv/bin/pytest backend/tests/unit -v

# Frontend (build de producción + 9 pruebas con Vitest)
cd frontend && npm run build && npm run test
```

## Fuentes de datos y atribución

- **Sentinel-2 L2A:** ESA Copernicus, accedido vía [Element 84 Earth Search](https://earth-search.aws.element84.com/v1) y [Microsoft Planetary Computer](https://planetarycomputer.microsoft.com/api/stac/v1).
- **Corrientes, oleaje y viento:** [Open-Meteo Marine & Weather API](https://open-meteo.com/) (con soporte opcional para Copernicus Marine CMEMS).
- **Líneas de costa:** © colaboradores de [OpenStreetMap](https://www.openstreetmap.org/copyright) (vía Overpass API) y respaldo offline [Natural Earth](https://www.naturalearthdata.com/) 1:10m.
- **Mapas base en cliente:** Esri World Topo Map / Esri World Imagery.
