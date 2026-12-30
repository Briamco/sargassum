# Plan TDD (Test-Driven Development) — SargazoRD Prototype

## 1. Filosofía TDD para Motores Geoespaciales
En un sistema científico-geoespacial, el ciclo **Red $\rightarrow$ Green $\rightarrow$ Refactor** debe validar tanto la lógica de negocio (API/UI) como las **invariantes físicas y numéricas** (cero `NaN`, conservación de límites, detección sin falsos positivos).

**Regla de oro:** Ningún módulo del `backend/app/core/` se implementa sin antes escribir su suite de pruebas unitarias con datos sintéticos (mocks) que corran en menos de 3 segundos sin conexión a internet.

## 2. Pirámide de Pruebas

| Nivel | Herramienta | Qué valida | Red / Internet |
| :--- | :--- | :--- | :--- |
| **Unitarias (Core)** | `pytest` | Snap A–B, cálculo FAI/histéresis, deriva de Stokes, clamp 2D, RK2, serialización JSON estricta. | No (100% offline) |
| **Contrato API** | `pytest` + `TestClient` | Validación Pydantic (`point_a`, `point_b`, `forecast_hours`, `date_range` opcional), códigos HTTP 202/200/422. | No (motor mockeado) |
| **Integración (Científica)** | `pytest -m slow` | Regresión contra escenas reales conocidas: **18 jul 2026** (balsas > 0) y **25 dic 2026** (0 falsos positivos). | Sí (STAC + Open-Meteo) |
| **Frontend / UI** | `Vitest` + `Playwright` | Selección de 2 puntos en mapa, toggle de fecha opcional, selector de horas, renderizado de resultado. | Mock API (MSW) |

## 3. Especificación de Casos de Prueba (Backend)

### 3.1 Módulo `coastline.py` (`tests/unit/test_coastline.py`)
1. `test_snap_points_to_coastline_valid`: Dos puntos cerca de Cap Cana se proyectan correctamente y generan un corredor `Polygon` válido con área $> 0$.
2. `test_reject_points_too_far_from_coast`: Un punto en medio del mar ($> 5\text{ km}$ de la costa) lanza `CoastlineDistanceError`.
3. `test_reject_segment_too_short_or_too_long`: Un tramo $< 0.5\text{ km}$ o $> 60\text{ km}$ lanza `InvalidSegmentLengthError`.
4. `test_dynamic_aoi_scales_with_forecast_hours`: El AOI calculado para `120h` cubre estrictamente más área mar adentro que el AOI para `24h`.

### 3.2 Módulo `ocean_field.py` (`tests/unit/test_ocean_field.py`)
1. `test_stokes_drift_physical_bounds`: Para oleaje extremo ($H_s = 10\text{ m}, T_p = 3\text{ s}$), $|\vec{u}_{\text{Stokes}}| \le 0.35\text{ m/s}$. Para $H_s = 0$ o $T_p < 1.5\text{ s}$, retorna `(0.0, 0.0)`.
2. `test_no_extrapolation_overflow_outside_grid`: Evaluar `campo_2d.velocidad()` en coordenadas muy fuera del grid (ej. `lat=10.0, lon=-75.0`) devuelve valores finitos acotados en $[-2.5, 2.5]\text{ m/s}$, nunca `NaN` ni `Inf`.

### 3.3 Módulo `satellite.py` (`tests/unit/test_satellite.py`)
1. `test_fai_hysteresis_rejects_flat_cloud_halo`: Una matriz sintética con un parche de $10\text{ px}$ de $\text{FAI}_{\text{rel}} = 0.045$ (halo de nube plano) retorna `0` balsas.
2. `test_fai_hysteresis_keeps_real_raft_with_edges`: Una balsa sintética con núcleo $\text{FAI}_{\text{rel}} = 0.12$ rodeado de bordes de $0.040$ conserva el área completa (núcleo + bordes).

### 3.4 Módulo `simulator.py` (`tests/unit/test_simulator.py`)
1. `test_particle_stops_on_coastline_and_records_eta`: En un campo uniforme hacia el oeste ($u = -0.5\text{ m/s}, v = 0$), una balsa a $1.8\text{ km}$ de la costa vara en $\approx 1.0\text{ h}$ con `prob_varamiento_pct == 100.0`.
2. `test_particle_exiting_domain_freezes_without_nan`: Una partícula empujada hacia afuera del borde sur/oeste se congela sin producir `NaN` y el GeoJSON pasa `json.dumps(..., allow_nan=False)`.

### 3.5 Módulo `api/routes.py` (`tests/unit/test_api.py`)
1. `test_post_prediction_without_date_range_uses_realtime_default`: Omitir `date_range` es válido (`202 Accepted`) y configura ventana automática de los últimos 7 días.
2. `test_post_prediction_with_valid_date_range`: Enviar `start_date <= end_date` es aceptado (`202 Accepted`).
3. `test_post_prediction_invalid_date_range_returns_422`: Enviar `start_date > end_date` devuelve `422 Unprocessable Entity`.
4. `test_post_prediction_invalid_forecast_hours_returns_422`: Enviar `forecast_hours = 0` o `forecast_hours = 200` devuelve `422`.

## 4. Comandos de Verificación
```bash
# 1. Suite rápida TDD (debe correr en < 3s antes de cada commit)
pytest backend/tests/unit -v

# 2. Suite de regresión científica real (ejecutar al tocar parámetros espectrales/físicos)
pytest backend/tests/integration -m slow -v

# 3. Frontend
cd frontend && npm run test
```