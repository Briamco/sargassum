# Especificación de Producto (PRD) — SargazoRD Coastline Predictor (Prototipo v1)

## 1. Visión del Producto
Permitir a operadores turísticos, hoteles y gestores costeros en República Dominicana seleccionar **cualquier tramo de costa desde un Punto A hasta un Punto B** sobre un mapa interactivo y obtener una predicción probabilística de arribazón de sargazo para ese segmento específico, indicando **cuánto sargazo podría llegar (área y toneladas estimadas)** y **cuándo llegaría (ETA en hora local AST)**.

## 2. Alcance del Prototipo
El prototipo encapsula el motor científico ya validado (Sentinel-2 L2A + FAI con histéresis + campo oceánico 2D con deriva de Stokes e integración RK2) detrás de una interfaz web interactiva y una API REST asíncrona.

### 2.1 Funcionalidades Principales
1. **Selección de Tramo Costero (Punto A $\rightarrow$ Punto B):**
   * El usuario hace clic en el mapa para definir el **Punto A** (inicio del tramo) y el **Punto B** (fin del tramo).
   * El sistema proyecta (*snap*) ambos puntos sobre la línea de costa real (OpenStreetMap) y construye automáticamente un **corredor costero objetivo** (polígono buffer mar adentro de $500\text{ m}$ a $1{,}000\text{ m}$ a lo largo del tramo seleccionado).
   * El sistema calcula dinámicamente el **Área de Interés (AOI) oceánica** aguas arriba (mar adentro hacia el este/sureste) proporcional al horizonte de pronóstico elegido.
2. **Rango de Fechas (Opcional):**
   * **Modo Tiempo Real (por defecto, si se omite):** Busca automáticamente la pasada más reciente de Sentinel-2 L2A con cobertura de nubes aceptable en los últimos 7 días.
   * **Modo Histórico / Auditoría (opcional):** El usuario puede indicar `fecha_inicio` y `fecha_fin` (formato ISO `YYYY-MM-DD`) para analizar un evento pasado (ej. `2026-07-17` a `2026-07-20`).
3. **Horizonte de Predicción a Futuro (Configurable):**
   * Selector de horizonte de pronóstico: `24h`, `48h`, `72h`, `96h` o `120h` (por defecto `72h`, máximo `120h` / 5 días).
4. **Resultados Operativos:**
   * **Semáforo de Riesgo:** `LIMPIO`, `BAJO`, `MEDIO`, `ALTO`.
   * **Métricas clave:** Número de balsas con probabilidad de impacto $\ge 5\%$, área esperada ($\text{m}^2$), biomasa estimada (toneladas), ventana de llegada más temprana y mediana en hora local de RD (`America/Santo_Domingo`, AST).
   * **Visualización Geoespacial:** Mapa interactivo con el tramo A–B resaltado, polígonos de balsas detectadas, trayectorias curvas de deriva y puntos de varamiento proyectados.

## 3. Flujo de Usuario (UX)
1. El usuario abre el visor web centrado en la Costa Este de RD.
2. Hace clic en **Punto A** y **Punto B** sobre la costa (puede arrastrar los marcadores para ajustar).
3. *(Opcional)* Despliega "Opciones Avanzadas" para fijar un rango de fechas histórico.
4. Selecciona el horizonte de pronóstico futuro (ej. `48 horas` o `5 días`).
5. Pulsa **"Ejecutar Predicción"**.
6. La interfaz muestra el estado del trabajo (`Consultando satélite` $\rightarrow$ `Detectando balsas` $\rightarrow$ `Simulando corrientes 2D` $\rightarrow$ `Listo`).
7. Se renderizan las capas GeoJSON en el mapa y el panel lateral muestra el boletín operativo descargable.

## 4. Restricciones y Reglas de Negocio
* **Longitud máxima del tramo A–B:** Entre $0.5\text{ km}$ y $60\text{ km}$ (para mantener tiempos de cómputo y precisión espacial óptimos).
* **Validación geográfica:** Ambos puntos deben estar a menos de $5\text{ km}$ de la línea de costa registrada; de lo contrario, la API devuelve error `422 Unprocessable Entity`.
* **Cero falsos positivos en días limpios:** Se mantienen estrictamente los umbrales de histéresis validados (`UMBRAL_FAI_REL = 0.035`, `MIN_FAI_PICO_BALSA = 0.065`, `MIN_NIR_RED_PICO_BALSA = 0.055`).
* **JSON estricto:** Ninguna respuesta puede contener valores `NaN` o `Infinity`.