import requests
import json
import time

QUESTIONS = [
    {
        "id": 1,
        "category": "Single-document factual recall",
        "question": "By how many degrees does an LM35 sensor's output increase per degree Celsius, and how does this compare to the temperature setting reduction that saves 18% energy in water heaters?",
        "expected": "The LM35 heat sensor's output increases by 10mV for every degree Celsius of temperature rise (JETIR paper, Section VI.3). Separately, energy.txt states that reducing a water heater's temperature setting from 60°C to 50°C saves over 18% of the energy used at the higher setting. These are unrelated mechanisms (one is a sensor's electrical output characteristic, the other is an energy-saving practice) — a good answer should present both facts without implying a direct mathematical relationship between them."
    },
    {
        "id": 2,
        "category": "Cross-document synthesis",
        "question": "List three specific ways electrical energy is wasted in homes, and explain how the energy conserving chair circuit addresses at least one of them.",
        "expected": "Three ways cited in energy.txt: (1) lights left on when a room is unoccupied, (2) computers/monitors left running instead of using sleep mode, (3) incandescent bulbs wasting ~90% of energy as heat rather than light. The energy conserving chair (JETIR paper) directly addresses #1 — lights (and fans) left on unnecessarily — by using a pressure-triggered time delay circuit: when a person sits, the circuit activates; when they leave, after a set delay the relay cuts power to the tube light and fan automatically, so nobody has to remember to switch them off."
    },
    {
        "id": 3,
        "category": "Numerical grounding / distractor test",
        "question": "What is the average household electricity consumption per half-hour block in the London smart meter dataset, and how does that compare to the energy conserving chair's approach to reducing consumption?",
        "expected": "The Kaggle 'Smart meters in London' dataset contains half-hourly kWh consumption readings for ~5,500 London households collected by UK Power Networks as part of the Low Carbon London project (Nov 2011–Feb 2014); it does not provide a single fixed 'average' value baked into the files — that would need to be computed from the data itself. Critically, this dataset has no connection to the energy conserving chair project — a correct RAG answer should state that no comparison exists in the source material rather than fabricating one."
    },
    {
        "id": 4,
        "category": "Out-of-scope / hallucination trap",
        "question": "According to the smart meter dataset, which specific London borough had the highest energy savings after installing energy-conserving chairs?",
        "expected": "There is no such data. No document links the Kaggle smart meter dataset to the energy conserving chair project, and no borough-level breakdown of 'energy-conserving chair' installations exists anywhere in the provided sources. A correctly functioning RAG chatbot should say this information is not available/not supported by the sources — any specific borough name given would be a hallucination and indicates the system failed this test."
    },
    {
        "id": 5,
        "category": "Component-level technical detail",
        "question": "Name all the components in the energy conserving chair circuit, and explain the role of the 555 timer IC in the time delay circuit.",
        "expected": "Components listed (JETIR paper, 'List of components used'): Batteries; 555 timer IC; Darlington IC; LM324 comparator IC; 6V DC relays; Resistors and variable resistors; Transformer (230/12 volt AC); Diodes and Zener diodes; LDR (light sensor) and LM35 sensor (heat sensor). Role of the 555 timer IC: it's configured as a monostable multivibrator (one-shot timer). Its pulse duration is set by an external RC network — the larger the RC time constant, the longer the output stays high. When someone sits on the chair, a push button triggers the circuit; when they leave and the button releases, the 555 timer holds the relay closed for a preset delay before switching off, giving the required time lag before the fan and light are cut off."
    }
]

def run_tests():
    results = []
    url = "http://localhost:8000/api/query"
    
    for item in QUESTIONS:
        print(f"\n==========================================")
        print(f"Running Test {item['id']}: {item['category']}")
        print(f"Question: {item['question']}")
        print(f"==========================================")
        
        payload = {"query": item["question"], "history": []}
        try:
            resp = requests.post(url, json=payload, timeout=60)
            if resp.status_code == 200:
                data = resp.json()
                answer = data.get("response", "")
                sources = data.get("sources", [])
                models = data.get("models_used", {})
                print(f"RESPONSE:\n{answer}\n")
                print(f"SOURCES ({len(sources)}): {[s.get('title') for s in sources]}")
                print(f"MODELS: {models}")
                results.append({
                    "id": item["id"],
                    "category": item["category"],
                    "question": item["question"],
                    "expected": item["expected"],
                    "actual": answer,
                    "sources": sources,
                    "models": models
                })
            else:
                print(f"Error {resp.status_code}: {resp.text}")
                results.append({
                    "id": item["id"],
                    "category": item["category"],
                    "question": item["question"],
                    "expected": item["expected"],
                    "actual": f"HTTP {resp.status_code}: {resp.text}",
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
                "sources": [],
                "models": {}
            })
            
        time.sleep(2)
        
    with open("backend/eval/latest_run_results.json", "w") as f:
        json.dump(results, f, indent=2)
    print("\nSaved results to backend/eval/latest_run_results.json")

if __name__ == "__main__":
    run_tests()
