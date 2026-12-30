# AGENTS.md — Guía de Desarrollo Guiado por Agentes (SargazoRD Prototype)

Este archivo define el contrato operativo para agentes de programación autónomos (Claude Code, Cursor, Windsurf, Copilot Workspace, etc.) que trabajen en este repositorio.

## 1. Contexto y Fuente de Verdad

Antes de escribir cualquier código, el agente DEBE leer en orden:

1. `docs/prd.md` (qué construir y reglas de negocio).
2. `docs/sdd.md` (cómo está diseñado, contratos API y física).
3. `docs/tdd.md` (qué pruebas deben pasar primero).

## 2. Principios No Negociables (Guardrails)

- **TDD Estricto:** Para cada tarea, escribe primero el test en `tests/`, verifica que falle (`RED`), implementa el mínimo código necesario para que pase (`GREEN`), y refactoriza sin romper tests.
- **Cero `NaN` en GeoJSON:** Toda serialización GeoJSON debe usar `json.dump(..., allow_nan=False)` o validación equivalente en Pydantic.
- **Sin Extrapolación Oceánica:** `RegularGridInterpolator` SIEMPRE debe usar `bounds_error=False, fill_value=0.0` combinado con `np.clip` de coordenadas al dominio del grid.
- **No Alterar Umbrales Científicos sin Evidencia:** No modifiques `UMBRAL_FAI_REL`, `MIN_FAI_PICO_BALSA`, `MIN_NIR_RED_PICO_BALSA`, `ALPHA_VIENTO` ni `K_DIFUSION` a menos que una tarea lo solicite explícitamente y pase la prueba de regresión de diciembre (0 falsos positivos) y julio.
- **Manejo de Fechas:** Todos los cálculos internos y llamadas a STAC/Open-Meteo se hacen en **UTC**. La conversión a **AST (`UTC-4`)** ocurre únicamente al formatear el resumen de salida para el cliente.

## 3. Hoja de Ruta por Tickets para Agentes

Ejecuta los tickets de forma secuencial. No pases al siguiente ticket hasta que el comando de verificación del ticket actual esté en verde.

### Ticket 1: Scaffolding y Schemas Pydantic

- **Objetivo:** Crear la estructura `backend/` con FastAPI, configuración en `config.py` y schemas Pydantic (`PredictionRequest`, `DateRange`, `PredictionResponse`) validando `point_a`, `point_b`, `forecast_hours` (`6` a `120`) y `date_range` opcional.
- **Verificación:** `pytest backend/tests/unit/test_api.py -v`

### Ticket 2: Módulo de Corredor Costero (`core/coastline.py`)

- **Objetivo:** Implementar la carga/cache de `costa_este_rd.geojson`, el _snap_ de `point_a` y `point_b` a la línea costera en UTM 19N (`EPSG:32619`), extracción del sub-tramo, creación del polígono corredor objetivo y cálculo dinámico del AOI oceánico según `forecast_hours`.
- **Verificación:** `pytest backend/tests/unit/test_coastline.py -v`

### Ticket 3: Motor Oceanográfico 2D (`core/ocean_field.py`) y Simulador RK2 (`core/simulator.py`)

- **Objetivo:** Migrar `CampoOceanico2D` (con `np.clip`, Stokes drift y soporte opcional CMEMS) y `simular_deriva_regional` (RK2 + `fuera_dominio`) adaptados para evaluar impacto contra el polígono corredor A–B.
- **Verificación:** `pytest backend/tests/unit/test_ocean_field.py backend/tests/unit/test_simulator.py -v`

### Ticket 4: Detector Satelital STAC (`core/satellite.py`)

- **Objetivo:** Migrar la búsqueda multi-tile Sentinel-2 L2A (Earth Search + fallback Planetary Computer) con soporte para `date_range` opcional (si es `None`, usar `[hoy - 7 días, hoy]`) y detección FAI con histéresis.
- **Verificación:** `pytest backend/tests/unit/test_satellite.py -v`

### Ticket 5: Orquestador Asíncrono y Endpoints REST

- **Objetivo:** Conectar `POST /api/v1/predictions` (usando `BackgroundTasks` de FastAPI) y `GET /api/v1/predictions/{job_id}` con estados (`queued`, `running`, `completed`, `failed`) y persistencia ligera en memoria/SQLite.
- **Verificación:** `pytest backend/tests/unit -v`

### Ticket 6: Frontend Interactivo (`frontend/`)

- **Objetivo:** Crear aplicación Next.js + Tailwind + MapLibre GL JS con:
  - Selección interactiva de **Punto A** y **Punto B** en el mapa.
  - Panel lateral con selector de horizonte (`24h`–`120h`) y sección colapsable de **rango de fechas opcional**.
  - Polling a `GET /api/v1/predictions/{job_id}` y renderizado de capas GeoJSON (corredor, balsas, trayectorias y puntos de impacto).
- **Verificación:** `cd frontend && npm run build && npm run test`

## 4. Formato de Reporte del Agente al Finalizar cada Ticket

Al terminar un ticket, el agente debe reportar de forma concisa:

1. Archivos creados o modificados.
2. Salida exacta del comando de pruebas (`pytest` / `npm test`).
3. Cualquier suposición tomada o deuda técnica detectada.
