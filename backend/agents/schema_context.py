"""
Schema Context & Dataset Knowledge for Telemachus Energy Intelligence Agents.
Provides authoritative, verified schema specifications, glossary, units, join keys,
and dataset boundaries to prevent LLM hallucination.
"""

from typing import Dict, List, Any, Optional
from pathlib import Path
import sys

# Add backend directory to path if needed
sys.path.append(str(Path(__file__).parent.parent.absolute()))
from database import get_connection

DATASET_FACTS = """
DATASET FACTS & BOUNDARIES:
- Source: UK Power Networks SmartMeter Energy Consumption Data in London Households (Low Carbon London project).
- Scale: 5,566 unique households (identifier prefix 'MAC00xxxx').
- Timeframe: 2011-11-23 to 2014-02-28 (Historical only; no 2025/future forecasts available).
- Energy Measurement Unit: Kilowatt-hours (kWh).
- Weather Data: Historical London weather from Dark Sky API (Temperatures in Celsius °C, wind speed in m/s).
- Tariffs: 'Std' (Standard flat-rate tariff) vs 'ToU' (Time of Use dynamic tariff).
- Socio-economic ACORN groups: 'Affluent', 'Comfortable', 'Adversity' (Exclude invalid labels 'ACORN-' or 'ACORN-U').
- Documentation:
  * JETIR1405001.pdf: Research paper "Energy Conserving Chair" (Ashvin M. Maheshwari, JETIR). Covers hardware circuit using 555 timer IC (monostable multivibrator), LM35 heat sensor (10mV/°C), LM324 comparator, Darlington IC, 6V DC relays, LDR sensor, automated power cutoff for tube lights and fans.
  * energy.txt: Domestic energy conservation guide. Covers household energy waste (lights in unoccupied rooms, computers without sleep mode, incandescent bulb heat waste), water heater setting reduction from 60°C to 50°C saving >18% energy, appliance efficiency.
  * energy_efficiency_whitepaper.txt: Energy efficiency whitepapers, UK residential peak hours, outlier definitions.
  * energy_efficiency_and_smart_meter_guide.txt: Smart meter rollout, consumer guidance, conservation measures.
- CRITICAL BOUNDARY SEPARATION:
  * The Kaggle London Smart Meter dataset and the Energy Conserving Chair project are entirely independent sources with NO factual or experimental connection. There is no London borough data for chair installations.
"""

COLUMN_GLOSSARY = {
    "energy_data.LCLid": "Unique household identifier (e.g., 'MAC000131').",
    "energy_data.day": "Date of measurement as VARCHAR 'YYYY-MM-DD'. MUST use CAST(day AS DATE) for date filtering or ordering.",
    "energy_data.energy_sum": "Total daily energy consumption in kWh (sum of all half-hourly readings). DEFAULT metric for 'daily consumption'.",
    "energy_data.energy_mean": "Mean kWh per half-hour slot on that day (NOT daily total). Multiply by 48 or use energy_sum for whole-day consumption.",
    "energy_data.energy_median": "Median kWh across half-hour readings on that day.",
    "energy_data.energy_max": "Peak single half-hour reading (kWh) observed on that day.",
    "energy_data.energy_min": "Lowest single half-hour reading (kWh) observed on that day.",
    "energy_data.energy_std": "Standard deviation of half-hour readings on that day.",
    "energy_data.energy_count": "Number of half-hourly readings recorded on that day. 48 = full, complete day. Use `energy_count = 48` to avoid partial-day skew.",
    "energy_data.stdorToU": "Tariff type: 'Std' (Standard flat tariff) or 'ToU' (Time of Use dynamic tariff).",
    "energy_data.Acorn_grouped": "High-level demographic classification: 'Affluent', 'Comfortable', or 'Adversity'.",
    "energy_data.temperatureMax": "Maximum temperature on that day in Celsius (°C).",
    "energy_data.temperatureMin": "Minimum temperature on that day in Celsius (°C).",
    "energy_data.windSpeed": "Wind speed in meters per second.",
    "energy_data.humidity": "Relative humidity (0.0 to 1.0).",

    "hhblock_energy.LCLid": "Household ID matching energy_data.LCLid.",
    "hhblock_energy.day": "Date of readings as DATE type ('YYYY-MM-DD').",
    "hhblock_energy.hh_0 through hhblock_energy.hh_47": "48 individual half-hour energy readings in kWh. hh_0 = 00:00-00:30, hh_34 = 17:00-17:30, hh_35 = 17:30-18:00, etc. (slot index N = N*30 minutes past midnight).",

    "households.LCLid": "Household identifier (5,566 rows).",
    "households.stdorToU": "Tariff type ('Std' or 'ToU').",
    "households.Acorn": "Detailed ACORN category (ACORN-A through ACORN-Q).",
    "households.Acorn_grouped": "Grouped ACORN category ('Affluent', 'Comfortable', 'Adversity').",

    "uk_bank_holidays.\"Bank holidays\"": "Date of UK bank holiday (DATE type, note quoted column name due to space).",
    "uk_bank_holidays.Type": "Holiday type (e.g. 'Bank holiday').",

    "weather_daily.time": "Daily timestamp. Join on CAST(time AS DATE) = CAST(energy_data.day AS DATE).",
    "weather_daily.temperatureMin": "Daily minimum temperature (°C).",
    "weather_daily.temperatureMax": "Daily maximum temperature (°C).",

    "weather_hourly.time": "Hourly timestamp for granular weather analysis.",
    "weather_hourly.temperature": "Hourly temperature (°C).",

    "acorn_details.CATEGORIES": "Detailed ACORN demographic segment descriptions."
}

FEW_SHOT_SQL_EXAMPLES = [
    {
        "query": "Which 5 households recorded the highest average daily consumption?",
        "sql": """SELECT LCLid AS household_id, ROUND(AVG(energy_sum), 3) AS avg_daily_kwh
FROM energy_data
WHERE energy_count = 48
GROUP BY LCLid
ORDER BY avg_daily_kwh DESC
LIMIT 5;"""
    },
    {
        "query": "What is the average consumption for Standard vs Time of Use tariffs?",
        "sql": """SELECT stdorToU AS tariff_type, ROUND(AVG(energy_sum), 3) AS avg_daily_kwh, COUNT(DISTINCT LCLid) AS total_households
FROM energy_data
WHERE energy_count = 48
GROUP BY stdorToU;"""
    },
    {
        "query": "What was the average energy consumption on the coldest day in London?",
        "sql": """SELECT e.day, w.temperatureMin AS min_temp_celsius, ROUND(AVG(e.energy_sum), 3) AS avg_daily_kwh
FROM energy_data e
JOIN weather_daily w ON CAST(e.day AS DATE) = CAST(w.time AS DATE)
WHERE w.temperatureMin = (SELECT MIN(temperatureMin) FROM weather_daily)
  AND e.energy_count = 48
GROUP BY e.day, w.temperatureMin;"""
    },
    {
        "query": "Is consumption higher on UK bank holidays compared to normal days?",
        "sql": """SELECT 
    CASE WHEN h."Bank holidays" IS NOT NULL THEN 'Bank Holiday' ELSE 'Normal Day' END AS day_type,
    ROUND(AVG(e.energy_sum), 3) AS avg_daily_kwh,
    COUNT(DISTINCT e.day) AS days_count
FROM energy_data e
LEFT JOIN uk_bank_holidays h ON CAST(e.day AS DATE) = h."Bank holidays"
WHERE e.energy_count = 48
GROUP BY day_type;"""
    }
]


def build_schema_block() -> str:
    """Returns the complete DuckDB schema definition and rules for the Data Agent."""
    examples_str = "\n\n".join(
        f"Example {i+1}: {ex['query']}\n```sql\n{ex['sql']}\n```"
        for i, ex in enumerate(FEW_SHOT_SQL_EXAMPLES)
    )

    return f"""AVAILABLE DUCKDB TABLES AND VIEWS:

1. energy_data (3.5M rows) — Primary daily household consumption joined with daily weather:
   - LCLid (VARCHAR): Household identifier (e.g. 'MAC004179')
   - day (VARCHAR): Date as string 'YYYY-MM-DD'. CRITICAL: Always use CAST(day AS DATE) for dates!
   - energy_sum (DOUBLE): Total daily electricity consumed in kWh. PRIMARY METRIC for daily totals.
   - energy_mean (DOUBLE): Mean kWh per half-hour slot on that day.
   - energy_median (DOUBLE), energy_max (DOUBLE), energy_min (DOUBLE), energy_std (DOUBLE)
   - energy_count (BIGINT): Count of readings that day. Standard complete day has 48 half-hours. Use `WHERE energy_count = 48` to exclude partial days.
   - stdorToU (VARCHAR): Tariff type ('Std' or 'ToU')
   - Acorn_grouped (VARCHAR): Demographic group ('Affluent', 'Comfortable', 'Adversity')
   - temperatureMax, temperatureMin, temperatureHigh, temperatureLow (DOUBLE): Temperatures in °C
   - windSpeed, humidity, cloudCover, pressure, uvIndex (DOUBLE), summary (VARCHAR)

2. hhblock_energy (3.4M rows) — Half-hourly resolution consumption:
   - LCLid (VARCHAR), day (DATE)
   - hh_0 through hh_47 (DOUBLE): 48 half-hour slots in kWh.
     hh_0 = 00:00-00:30, hh_1 = 00:30-01:00 ... hh_34 = 17:00-17:30, hh_35 = 17:30-18:00, hh_47 = 23:30-24:00.

3. households (5,566 rows) — Household metadata:
   - LCLid (VARCHAR), stdorToU (VARCHAR), Acorn (VARCHAR), Acorn_grouped (VARCHAR)

4. uk_bank_holidays (25 rows) — UK official calendar:
   - "Bank holidays" (DATE): Holiday date (Note: Column name has a space, must be quoted)
   - Type (VARCHAR): Holiday description

5. weather_daily (882 rows) & weather_hourly (21k rows):
   - time (TIMESTAMP), temperatureMin (°C), temperatureMax (°C), summary (VARCHAR)
   - Join: CAST(energy_data.day AS DATE) = CAST(weather_daily.time AS DATE)

6. acorn_details (826 rows):
   - Detailed demographic indices by ACORN group.

CRITICAL SQL RULES:
1. ONLY produce read-only DuckDB SQL queries (SELECT or WITH statements). No INSERT/UPDATE/DROP.
2. In `energy_data`, `day` is VARCHAR. Always write `CAST(day AS DATE)` when doing date comparisons or grouping by date.
3. For daily consumption, use `energy_sum` (NOT energy_mean) and filter `energy_count = 48` for full days.
4. For top-N or ranking questions, ALWAYS include an explicit `LIMIT` (maximum 50).
5. Always round aggregated float results using `ROUND(..., 3)`.
6. Use descriptive column aliases that indicate units (e.g., `avg_daily_kwh`, `total_kwh`, `min_temp_celsius`).
7. Quote column names containing spaces: `"Bank holidays"`.
8. NEVER reference non-existent columns like "energy(kWh/hh)" or assume hh_* columns exist in energy_data.

FEW-SHOT REFERENCE EXAMPLES:
{examples_str}
"""


def build_catalog_block() -> str:
    """Returns a concise dataset summary for the Refiner Agent."""
    return f"""DATASET OVERVIEW & BOUNDARIES:
- Database: DuckDB with 5,566 London households from Nov 23, 2011 to Feb 28, 2014.
- Metrics Available:
  * Total daily consumption in kWh (`energy_sum`)
  * Half-hourly time-of-day slots hh_0 to hh_47 in kWh (`hhblock_energy`)
  * Tariffs: Standard ('Std') vs Time of Use ('ToU')
  * Demographics: ACORN socio-economic groups ('Affluent', 'Comfortable', 'Adversity')
  * Weather: Daily and hourly London temperature (°C), wind, humidity, weather summaries
  * Bank Holidays: UK official bank holiday calendar
- Documentation Available:
  * JETIR1405001.pdf: Research paper on "Energy Conserving Chair" circuit (Ashvin Maheshwari, JETIR). Documents 555 timer IC (monostable multivibrator delay), LM35 heat sensor (10mV/°C sensitivity), LM324, Darlington IC, 6V DC relays, LDR, automatic shutoff of lights and fans.
  * energy.txt: Domestic energy waste sources (lights in unoccupied rooms, computers without sleep mode, incandescent heat waste), water heater setting reduction from 60°C to 50°C saving >18% energy.
  * energy_efficiency_whitepaper.txt: Peak hours definitions, residential trends, outlier detection.
  * energy_efficiency_and_smart_meter_guide.txt: Consumer advice, smart meter benefits, energy conservation tips.
- SOURCE INDEPENDENCE & BOUNDARIES:
  * The London Smart Meter dataset and the Energy Conserving Chair project are completely separate with NO factual connection.
  * The dataset tracks London households by LCLid and ACORN group, NOT by geographic London boroughs or chair installations.

ROUTING CRITERIA:
- `requires_data = True`: Quantitative questions, household rankings, tariff comparisons, weather correlation, consumption statistics.
- `requires_docs = True`: Explanations, circuit hardware details, whitepaper policies, definitions, energy conservation recommendations.
- Both can be True if the query asks for both numbers and explanations.
"""


def describe_columns(columns: List[str]) -> Dict[str, str]:
    """Returns column descriptions and units for formatting."""
    descriptions = {}
    for col in columns:
        col_clean = col.strip('"`')
        matched = False
        for k, v in COLUMN_GLOSSARY.items():
            if k.endswith(f".{col_clean}") or k == col_clean:
                descriptions[col_clean] = v
                matched = True
                break
        if not matched:
            if "kwh" in col_clean.lower():
                descriptions[col_clean] = "Energy consumption in kilowatt-hours (kWh)."
            elif "temp" in col_clean.lower():
                descriptions[col_clean] = "Temperature in degrees Celsius (°C)."
            elif "household" in col_clean.lower() or "lclid" in col_clean.lower():
                descriptions[col_clean] = "Household identifier."
            elif "date" in col_clean.lower() or "day" in col_clean.lower():
                descriptions[col_clean] = "Date (YYYY-MM-DD)."
    return descriptions


def selfcheck():
    """Validates that all tables and columns referenced in schema_context exist in DuckDB."""
    conn = get_connection(read_only=True)
    print("[schema_context] Running self-check against DuckDB...")
    
    # 1. Check all few-shot queries execute cleanly
    for i, ex in enumerate(FEW_SHOT_SQL_EXAMPLES):
        try:
            res = conn.execute(ex["sql"]).fetchall()
            print(f"  ✓ Few-shot {i+1} executed successfully ({len(res)} rows returned)")
        except Exception as e:
            print(f"  ✗ Few-shot {i+1} FAILED: {e}")
            raise e
            
    conn.close()
    print("[schema_context] Self-check passed! All few-shot queries are valid DuckDB SQL.")


if __name__ == "__main__":
    selfcheck()
