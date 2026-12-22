# bcra-pagos-minoristas

[![CI](https://github.com/emiliodavola/bcra-pagos-minoristas/actions/workflows/test.yml/badge.svg)](https://github.com/emiliodavola/bcra-pagos-minoristas/actions/workflows/test.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
[![Python >=3.12](https://img.shields.io/badge/python-3.12%2B-3776AB)](pyproject.toml)

Herramienta en Python para descubrir, descargar, parsear, normalizar y almacenar los archivos XLSX publicados por el BCRA como datasets listos para análisis.

> Read this document in English: [README.md](README.md)

## Qué resuelve

Este proyecto convierte planillas XLSX dispersas en salidas reproducibles y orientadas a analítica, con énfasis en:

- descubrimiento automático de archivos publicados, incluso cuando cambian los nombres o URLs
- descarga trazable de los originales
- parseo de libros de Excel con metadatos de estructura
- normalización de tablas con columnas consistentes, sin acentos y en snake_case
- preservación de la fecha original y creación de una fecha mensual canónica al inicio de mes
- almacenamiento en Parquet y, de forma opcional, Delta Lake
- metadatos de ingesta para auditoría y repetibilidad

## Flujo general

El pipeline sigue esta secuencia:

1. Discovery: localiza los XLSX candidatos.
2. Downloader: descarga los archivos seleccionados al directorio raw.
3. Parser: extrae hojas, filas, columnas y tipos inferidos.
4. Normalizer: aplica reglas de normalización y metadatos de ingesta.
5. Storage: escribe salidas en data/curated.

## Estrategia de ramas

El proyecto mantiene una única rama persistente: `main`.

El trabajo se realiza en ramas de corta duración:

- `feature/<nombre>`: nuevas funcionalidades
- `fix/<nombre>`: corrección de errores
- `chore/<nombre>` / `docs/<nombre>`: tareas de mantenimiento y documentación, cuando corresponda

Las ramas de corta duración se eliminan después de integrarse en `main`.

## Estructura del repositorio

- src/bcra_pagos_minoristas: paquete principal.
- specs: especificaciones funcionales y de ingeniería.
- data/raw: archivos XLSX descargados.
- data/curated: datasets normalizados y almacenados.
- data/metadata: metadatos generados por los comandos CLI.
- tests: pruebas unitarias e integrales con fixtures locales.

## Requisitos

- Python 3.12 o superior.
- uv para instalar dependencias y ejecutar comandos.

## Instalación

```bash
uv sync
```

## Configuración

La configuración se lee desde bcra.toml por defecto. También se pueden usar variables de entorno con el prefijo BCRA__.

Ejemplo mínimo:

```toml
[source]
url = "https://www.bcra.gob.ar"
match_rules = ["\\.xlsx$"]
api_url = "https://svc-index.bcra.gob.ar"
timeout_seconds = 30

[download]
output_dir = "data/raw"
retries = 3
timeout_seconds = 30

[parser]
engine = "polars"

[storage]
format = "parquet"
output_dir = "data/curated"
partition_by = []
mode = "append"
```

Ejemplo de override por entorno:

```bash
set BCRA__PARSER__ENGINE=pandas
```

## Uso

La CLI expone cuatro comandos principales:

```bash
bcra-pagos-minoristas fetch
bcra-pagos-minoristas parse
bcra-pagos-minoristas build
bcra-pagos-minoristas run
```

Opciones globales:

- --config PATH: ruta al archivo TOML de configuración.
- --log-level LEVEL: nivel de logging.
- -v, --verbose: muestra logs JSON estructurados para diagnóstico (por defecto se muestra un resumen limpio).

Comandos:

- fetch: descubre y descarga XLSX.
- parse: convierte los libros descargados en datasets estructurados.
- build: normaliza y persiste en Parquet o Delta Lake.
- run: ejecuta el pipeline completo de punta a punta.

## Salidas esperadas

- data/raw: XLSX originales descargados.
- data/curated: datos listos para consulta analítica.
- data/metadata: JSON con metadatos de discovery, download, parse, build y run.

## Metadatos de ingesta

El pipeline genera archivos JSON en `data/metadata/` que documentan la estructura de cada dataset procesado. Estos archivos son **generables** (siempre se pueden regenerar desde los XLSX) por lo que **no se versionan en git**.

### Estructura de archivos

| Archivo | Contenido |
|---------|-----------|
| `fetch.json` | Resultados del discovery y las descargas |
| `parse.json` | Metadatos de parseo (hojas, filas, columnas, tipos) |
| `build.json` | Dataset normalizado + storage paths |
| `run.json` | Pipeline completo (discovery → parse → build) |

### Formato de `parse.json`

```json
{
  "sheet_names": ["Cheques", "Transferencias"],
  "row_counts": { "Cheques": 100, "Transferencias": 200 },
  "column_counts": { "Cheques": 5, "Transferencias": 8 },
  "inferred_types": {
    "Cheques": { "Fecha": "datetime64[ns]", "Cantidad": "int64" }
  },
  "header_row_index": { "Cheques": 0 }
}
```

### Formato de `build.json`

```json
{
  "normalized": {
    "sheet_names": ["Cheques"],
    "schema": {
      "Cheques": { "concepto": "str", "cantidad": "int64" }
    },
    "column_mapping": { ... },
    "row_counts": { "Cheques": 95 },
    "dropped_rows": { "Cheques": 5 },
    "schema_report": { ... }
  },
  "storage": {
    "paths": {
      "Cheques": "data/curated/Cheques/schema=xxxx/"
    },
    "format": "parquet",
    "row_counts": { "Cheques": 95 }
  }
}
```

## Pruebas

Las pruebas deben ser deterministas y no depender de endpoints en vivo.

```bash
uv run python -m pytest
```

## Estado del proyecto

El repositorio está alineado con una arquitectura modular y declarativa, pensada para sumar nuevos conjuntos de datos del BCRA sin romper el flujo existente.

## Licencia

Este proyecto se publica bajo la licencia MIT. Ver el archivo LICENSE.
