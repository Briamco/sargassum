# Software Design Document (SDD) — SargazoRD Coastline Predictor

## 1. Arquitectura General
Se adopta una arquitectura desacoplada orientada a servicios ligeros, ideal para un prototipo rápido pero escalable a producción:

```text
[Frontend: Next.js + MapLibre GL JS]
        │  REST (JSON / GeoJSON)
        ▼
[Backend API: FastAPI (Python 3.11+)]
        ├── Router /api/v1/predictions
        ├── Service: CoastlineCorridorBuilder (Shapely + OSM Cache)
        ├── Worker (BackgroundTasks / Celery):
        │     ├── SatelliteIngestor (STAC Earth Search / Planetary Computer)
        │     ├── SargassumDetector (Rasterio + FAI Histéresis)
        │     ├── OceanField2D (Open-Meteo Marine/Wind o CMEMS + Stokes)
        │     └── LagrangianSimulator (RK2 + Monte Carlo)
        └── Storage: SQLite / PostgreSQL (Jobs & Cache) + Disco local (GeoJSON)
```

## 2. Algoritmo de Generación de Zona Costera (Punto A $\rightarrow$ Punto B)
Para evitar que el usuario tenga que dibujar polígonos complejos:
1. **Snap a la costa:** Dado $P_A(\text{lon}_A, \text{lat}_A)$ y $P_B(\text{lon}_B, \text{lat}_B)$, se proyectan sobre la geometría `LineString` de la costa real (`costa_este_rd.geojson`) usando proyección métrica (`EPSG:32619`, UTM 19N).
2. **Extracción del sub-tramo:** Se calcula la distancia a lo largo de la línea (`line.project(pt)`) para $P_A$ y $P_B$ y se extrae el segmento exacto `substring(costa, d_A, d_B)`.
3. **Corredor Objetivo:** Se aplica un buffer de $800\text{ m}$ al sub-tramo en UTM 19N y se resta el polígono de tierra firme (dejando una pequeña tolerancia de $150\text{ m}$ tierra adentro para capturar impactos exactos en la orilla).
4. **Cálculo Dinámico del AOI Oceánico:**
   * A partir del bounding box del sub-tramo, se expande mar adentro una distancia $D_{\text{scan}}$ en función del horizonte $H$ (en horas) y una velocidad máxima conservadora $v_{\max} \approx 1.8\text{ km/h}$:
     $$D_{\text{scan}} = \min\left(85\text{ km},\; \max\left(20\text{ km},\; H \cdot 1.8\text{ km/h}\right)\right)$$
   * El límite este se recorta en $\text{lon} \le -67.98^\circ$ para excluir Isla de Mona e Isla Monito.

## 3. Modelo Físico y Detección (Core Engine)
* **Detección Satelital (Sentinel-2 L2A, 20 m):**
  * Bandas: `B02` (Blue), `B03` (Green), `B04` (Red), `B8A` (NIR), `B11` (SWIR), `SCL`.
  * Índice FAI:
    $$\text{FAI} = R_{\text{NIR}} - \left[ R_{\text{Red}} + (R_{\text{SWIR}} - R_{\text{Red}}) \cdot \frac{\lambda_{\text{NIR}} - \lambda_{\text{Red}}}{\lambda_{\text{SWIR}} - \lambda_{\text{Red}}} \right]$$
  * Validación por histéresis: píxeles con $\text{FAI}_{\text{rel}} > 0.035$ y $(R_{\text{NIR}} - R_{\text{Red}}) > 0.020$, agrupados en clústeres $\ge 4\text{ px}$ cuyo núcleo cumpla $\text{FAI}_{\max} \ge 0.065$ y $(R_{\text{NIR}} - R_{\text{Red}})_{\max} \ge 0.055$.
* **Transporte Lagrangiano 2D (RK2):**
  * Velocidad neta de superficie:
    $$\vec{u}_{\text{net}} = \vec{u}_{\text{corriente}} + \alpha \vec{u}_{\text{viento}} + \vec{u}_{\text{Stokes}}$$
    donde $\alpha = 0.015$ y la deriva de Stokes en aguas profundas es:
    $$|\vec{u}_{\text{Stokes}}| = \min\left(0.35,\; \frac{\pi^3 H_s^2}{g T_p^3}\right)$$
  * Interpolador `RegularGridInterpolator` con `np.clip` estricto al dominio de la malla y `fill_value=0.0` (prohibida la extrapolación lineal).
  * Integración Runge-Kutta de 2.º orden con paso $\Delta t = 1800\text{ s}$ (30 min) y difusión turbulenta $K = 12\text{ m}^2/\text{s}$.

## 4. Contrato de API (REST v1)

### `POST /api/v1/predictions`
Inicia una predicción para un tramo costero A–B.

**Request Body:**
```json
{
  "point_a": { "lat": 18.468, "lon": -68.395 },
  "point_b": { "lat": 18.504, "lon": -68.375 },
  "forecast_hours": 72,
  "date_range": {
    "start_date": "2026-07-17",
    "end_date": "2026-07-20"
  }
}
```
*Nota: `date_range` es estrictamente opcional (`null` o ausente = modo tiempo real, últimos 7 días).*

**Response (`202 Accepted`):**
```json
{
  "job_id": "pred_20261228_9f8a2c",
  "status": "queued",
  "created_at": "2026-07-18T15:30:00Z"
}
```

### `GET /api/v1/predictions/{job_id}`
Devuelve el estado o el resultado completo (métricas + GeoJSON).

**Response (`200 OK` cuando `status == "completed"`):**
```json
{
  "job_id": "pred_20261228_9f8a2c",
  "status": "completed",
  "metadata": {
    "scene_date_utc": "2026-07-18T15:17:50Z",
    "tiles_used": ["S2B_19QEA_20260718_0_L2A"],
    "forecast_hours": 72,
    "physics_source": "Malla 2D Open-Meteo (Corriente + Viento + Stokes)"
  },
  "summary": {
    "alert_level": "MEDIO",
    "threatening_rafts": 3,
    "expected_area_m2": 14890.0,
    "expected_tons": 29.8,
    "earliest_eta_hours": 5.25,
    "earliest_eta_ast": "2026-07-18 04:32 PM AST",
    "segment_length_km": 4.4
  },
  "geojson": {
    "type": "FeatureCollection",
    "features": []
  }
}
```

## 5. Estructura de Directorios Propuesta
```text
sargazo-rd-prototype/
├── AGENTS.md
├── docs/
│   ├── 01-PRD-y-Especificacion.md
│   ├── 02-SDD-Arquitectura.md
│   └── 03-TDD-Plan-de-Pruebas.md
├── backend/
│   ├── app/
│   │   ├── main.py
│   │   ├── api/routes.py
│   │   ├── schemas/prediction.py
│   │   ├── core/
│   │   │   ├── coastline.py      # Snap A->B y corredor objetivo
│   │   │   ├── satellite.py      # STAC + FAI Histéresis
│   │   │   ├── ocean_field.py    # Malla 2D + Stokes + Clamp
│   │   │   └── simulator.py      # RK2 + Monte Carlo
│   │   └── services/jobs.py
│   ├── tests/
│   │   ├── unit/
│   │   ├── integration/
│   │   └── fixtures/
│   └── requirements.txt
└── frontend/
    ├── src/
    │   ├── components/MapSelector.tsx
    │   ├── components/ControlPanel.tsx
    │   └── components/ResultsDrawer.tsx
    └── package.json
```