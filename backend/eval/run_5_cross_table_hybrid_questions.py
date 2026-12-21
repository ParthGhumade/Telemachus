import requests
import json
import time

HYBRID_CROSS_TABLE_QUESTIONS = [
    {
        "id": 1,
        "category": "Weather × Tariff Cross-Table Join + Dual-Doc Efficiency Synthesis",
        "tables_required": "energy_data JOIN weather_daily",
        "docs_required": "energy_efficiency_and_smart_meter_guide.txt, energy.txt",
        "question": "On the single coldest day recorded in the London weather dataset (by minimum temperature), what was the exact date, minimum temperature, and average daily electricity consumption (for complete 48-reading days) broken down by Standard (Std) versus Time of Use (ToU) tariffs? How do those winter heating loads relate to the percentage energy savings from lowering a space heating thermostat by 1°C versus reducing a water heater's temperature setting from 60°C to 50°C according to the reference documents?",
        "expected": "Data (energy_data JOIN weather_daily): The coldest day in the dataset was 2012-02-11 with a minimum temperature (temperatureMin) of -5.64 °C. On that date, Standard (Std) tariff households averaged 14.959 kWh/day (588 households) and Time of Use (ToU) tariff households averaged 14.273 kWh/day (107 households). Docs (energy_efficiency_and_smart_meter_guide.txt & energy.txt): Space heating accounts for ~62% of domestic energy expenditure, and lowering a space heating thermostat set-point by 1°C achieves an average 8% reduction in space heating energy. Separately, reducing a water heater's temperature setting from 60°C to 50°C saves over 18% of the energy used at the higher setting."
    },
    {
        "id": 2,
        "category": "Sub-Zero Weather × ACORN Socio-Economic Join + Insulation & LM35 Hardware Synthesis",
        "tables_required": "energy_data JOIN weather_daily",
        "docs_required": "energy_efficiency_and_smart_meter_guide.txt, JETIR1405001.pdf",
        "question": "Across all sub-zero days (where daily minimum temperature was strictly below 0°C) in the dataset, what was the average daily electricity consumption (for complete 48-reading days) for each of the three main ACORN socio-economic groups (Affluent, Comfortable, Adversity)? According to the documentation, by up to what percentage do cavity wall and loft insulation (>270mm) reduce heat loss during winter cold snaps, and how does the LM35 heat sensor circuit in the energy conserving chair respond electrically when surrounding temperature drops?",
        "expected": "Data (energy_data JOIN weather_daily): Across the 50 sub-zero days (temperatureMin < 0°C), average daily electricity consumption was 15.257 kWh/day for Affluent households, 12.683 kWh/day for Comfortable households, and 10.408 kWh/day for Adversity households. Docs (energy_efficiency_and_smart_meter_guide.txt & JETIR1405001.pdf): Cavity wall insulation and loft insulation above 270mm reduce domestic heat loss by up to 35%, smoothing out winter cold-snap consumption spikes. In the energy conserving chair's temperature-sensitive switch (JETIR1405001.pdf, Page 8), the LM35 heat sensor has a linear sensitivity of 10mV per degree Celsius; when surrounding temperature drops, the LM35 output voltage decreases, reducing the voltage on the non-inverting input terminal of the comparator below the reference voltage on the inverting terminal, which drives the comparator output to zero and opens the relay contacts to shut off power to the fan."
    },
    {
        "id": 3,
        "category": "UK Bank Holidays × Tariff Cross-Table Join (2013) + ToU Peak Shifting & 555 Timer Formula",
        "tables_required": "energy_data LEFT JOIN uk_bank_holidays",
        "docs_required": "energy_efficiency_and_smart_meter_guide.txt, JETIR1405001.pdf",
        "question": "In the year 2013, how did average daily household electricity consumption (for complete 48-reading days) on official UK Bank Holidays compare to normal non-holiday days for both Standard (Std) and Time of Use (ToU) tariffs? Furthermore, according to the documentation, what percentage of discretionary demand do Time of Use tariffs shift away from peak evening hours (and what is the average annual GBP saving), and what is the exact mathematical equation for the pulse width (tp) of the 555 timer IC in the energy conserving chair's time delay circuit?",
        "expected": "Data (energy_data LEFT JOIN uk_bank_holidays): In 2013, Standard (Std) tariff households averaged 10.711 kWh/day on UK Bank Holidays compared to 10.291 kWh/day on normal days, while Time of Use (ToU) households averaged 9.868 kWh/day on UK Bank Holidays compared to 9.440 kWh/day on normal days. Docs (energy_efficiency_and_smart_meter_guide.txt & JETIR1405001.pdf): Participating in dynamic Time of Use (ToU) tariffs shifts 8% to 14% of discretionary usage away from peak evening hours (16:00–20:00) and saves an average of £110 GBP annually. In the energy conserving chair's monostable 555 timer circuit (JETIR1405001.pdf, Page 7), the pulse width (time the output remains high while capacitor C charges to 2/3 VCC) is given by tp = 1.0986 * RA * C (or approximately 1.1 * RA * C), where RA is in ohms and C is in farads."
    },
    {
        "id": 4,
        "category": "Half-Hourly Block × Households Demographic Join + Phantom Standby, Incandescent Waste & LDR Night Circuit",
        "tables_required": "hhblock_energy JOIN households",
        "docs_required": "energy_efficiency_and_smart_meter_guide.txt, energy.txt, JETIR1405001.pdf",
        "question": "Joining the half-hourly block table (hhblock_energy) with the households table (households), what is the average electricity consumption in kWh during the evening peak half-hour slot hh_36 (18:00–18:30) for each combination of ACORN group (Affluent, Comfortable, Adversity) and tariff type (Std vs ToU)? In addition, what percentage of residential electricity is consumed by unmanaged phantom standby loads, what percentage of energy consumed by an ordinary incandescent bulb is given off as heat according to energy.txt, and how does the LDR light-sensitive switch in the energy conserving chair operate during nighttime versus daytime?",
        "expected": "Data (hhblock_energy JOIN households): During slot hh_36 (18:00–18:30), average consumption is: Affluent Std = 0.347 kWh (0.3465 kWh), Affluent ToU = 0.319 kWh (0.3191 kWh); Comfortable Std = 0.316 kWh (0.3164 kWh), Comfortable ToU = 0.286 kWh (0.2856 kWh); Adversity Std = 0.260 kWh (0.2595 kWh), Adversity ToU = 0.263 kWh (0.2632 kWh). Docs (energy_efficiency_and_smart_meter_guide.txt, energy.txt, JETIR1405001.pdf): Unmanaged phantom standby loads account for 6% to 9% of residential electricity consumption, and 90% of the energy consumed by an ordinary incandescent bulb is given off as heat rather than light. In the energy conserving chair's light-sensitive circuit (JETIR1405001.pdf, Page 7), an LDR is connected between the non-inverting terminal of the comparator IC and ground: at night, the LDR resistance increases, causing the non-inverting input voltage to exceed the inverting terminal voltage so the comparator output goes high and operates the 6V relay to switch on the tube light; during daylight, the non-inverting voltage drops below the inverting terminal voltage, keeping the light off."
    },
    {
        "id": 5,
        "category": "Three-Table Join (Energy × Bank Holidays × Weather) + Complete 9-Item Component List & Microwave Efficiency",
        "tables_required": "energy_data JOIN uk_bank_holidays JOIN weather_daily",
        "docs_required": "JETIR1405001.pdf, energy.txt",
        "question": "By joining energy_data, uk_bank_holidays, and weather_daily, identify the two coldest UK Bank Holidays in the dataset (ranked by lowest daily minimum temperature), reporting each holiday's name (Type), date, minimum and maximum temperatures, and average daily household consumption (for complete 48-reading days). Additionally, enumerate all 9 items from the 'List of components used' in the energy conserving chair paper and state the maximum percentage of cooking energy costs saved by using a microwave oven instead of a regular oven in energy.txt.",
        "expected": "Data (energy_data JOIN uk_bank_holidays JOIN weather_daily): The two coldest UK bank holidays are: (1) New Year's Day (substitute day) on 2012-02-01 with temperatureMin = -0.92 °C, temperatureMax = 3.36 °C, and average consumption = 13.865 kWh/day; (2) Good Friday on 2013-03-29 with temperatureMin = -0.52 °C, temperatureMax = 5.31 °C, and average consumption = 12.238 kWh/day. Docs (JETIR1405001.pdf Page 6 & energy.txt Page 1): The 9 components listed in 'List of components used' are: (1) Batteries, (2) 555 timer IC, (3) Darlington IC, (4) LM324 comparator IC, (5) 6V DC relays, (6) Resistors and variable resistors, (7) Transformer 230/12 volt AC, (8) Diodes and Zener diodes, and (9) LDR (light sensor) and LM35 sensor (heat sensor). According to energy.txt, using a microwave oven instead of a regular oven saves up to 50% on cooking energy costs (especially for small quantities of food)."
    }
]

def wait_for_health(url="http://localhost:8000/api/health", timeout=180):
    start = time.time()
    while time.time() - start < timeout:
        try:
            r = requests.get(url, timeout=5)
            if r.status_code == 200:
                print("Backend is healthy!")
                return True
        except Exception:
            pass
        time.sleep(2)
    return False

def run_benchmark():
    if not wait_for_health():
        print("Backend did not become healthy in time!")
        return

    url = "http://localhost:8000/api/query"
    results = []

    for item in HYBRID_CROSS_TABLE_QUESTIONS:
        print(f"\n==========================================")
        print(f"Running Hybrid Test {item['id']}: {item['category']}")
        print(f"Tables Required: {item['tables_required']}")
        print(f"Docs Required: {item['docs_required']}")
        print(f"==========================================")

        payload = {"query": item["question"], "history": []}
        try:
            resp = requests.post(url, json=payload, timeout=90)
            if resp.status_code == 200:
                data = resp.json()
                answer = data.get("response", "")
                sources = data.get("sources", [])
                sql_queries = data.get("sql_queries", [])
                data_rows = data.get("data_rows", 0)
                models = data.get("models_used", {})
                print(f"SQL QUERIES ({len(sql_queries)}):\n" + "\n---\n".join(sql_queries))
                print(f"\nDATA ROWS: {data_rows}")
                print(f"SOURCES ({len(sources)}): {[s.get('title') for s in sources]}")
                print(f"MODELS: {models}")
                print(f"\nRESPONSE:\n{answer}\n")
                results.append({
                    "id": item["id"],
                    "category": item["category"],
                    "tables_required": item["tables_required"],
                    "docs_required": item["docs_required"],
                    "question": item["question"],
                    "expected": item["expected"],
                    "actual": answer,
                    "sql_queries": sql_queries,
                    "data_rows": data_rows,
                    "sources": sources,
                    "models": models
                })
            else:
                print(f"HTTP {resp.status_code}: {resp.text}")
                results.append({
                    "id": item["id"],
                    "category": item["category"],
                    "question": item["question"],
                    "expected": item["expected"],
                    "actual": f"HTTP {resp.status_code}: {resp.text}",
                    "sql_queries": [],
                    "data_rows": 0,
                    "sources": [],
                    "models": {}
                })
        except Exception as e:
            print(f"Exception: {e}")
            results.append({
                "id": item["id"],
                "category": item["category"],
                "question": item["question"],
                "expected": item["expected"],
                "actual": f"Error: {e}",
                "sql_queries": [],
                "data_rows": 0,
                "sources": [],
                "models": {}
            })
        time.sleep(2)

    with open("backend/eval/hybrid_cross_table_results.json", "w") as f:
        json.dump(results, f, indent=2)
    print("\nSaved results to backend/eval/hybrid_cross_table_results.json")

if __name__ == "__main__":
    run_benchmark()
