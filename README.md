# ❄️ KohraShift: Intelligent Winter Safety for Every Delivery Rider

**Team Zero Bug** · Winter Hacks 2026 (WeMakeDevs × AWS Builder Center)

| | |
|---|---|
| **Live app** | https://kohrashift-hub-q3de3v.amplify.app |
| **Demo video** | https://youtu.be/zth3Jg-ebTU|
| **Backend** | AWS Lambda Function URL (`ap-south-1`) with a DynamoDB table |
| **Team Zerobug** | Navaneetha Mera, Samreen, Bathula Anusha |

---

## The problem

Every winter morning, delivery riders for food and grocery apps ride through fog and smog at 5 to 7 AM. Fog cuts visibility, the air is hard to breathe, and the cold slows reactions.

Riders are **paid per delivery**, so stopping means losing income. That is why "avoid riding in fog" does not work, and why a weather app that only shows numbers (visibility 90 m, AQI 230) does not help either. A rider needs a decision, a reason, and a way to keep earning.



## What KohraShift does

KohraShift turns raw weather and air-quality data into a **clear, explainable safety score** for riders and hub managers, then helps the hub act on it:

- The **hub manager** sees which areas are risky, plans shifts around them, and sends orders with a **fog bonus** that protects rider income.
- The **rider** gets one simple page with the reason, safety tips and the bonus, can **accept or reject** (nobody is forced), and hears the safety alert in **Hindi or English**.
- Everything is **transparent**: the score is plain rules with every penalty shown. There is no hidden AI guessing.

## Try it in 60 seconds (for judges)

1. Open the live app and click **▶ Guided demo** in the top bar. It walks through seven steps in a built-in **demo scenario** (dense fog), so it works even when the real weather is clear.
2. For the **AWS-backed flow**, open **Plan & Assign**, choose a city and shift, and send an order with a bonus to a rider. Open the rider link (a second tab, a phone, or the WhatsApp share button), tap **Accept** or **Reject**, and watch the manager's screen update.
3. For the **order flow**, open **Hub Command Centre**, create a demo order, click **🛵 Open Rider app** (it opens in a new tab), accept and start the order, and watch the hub show it as completed.
4. Use the **Live data / Demo scenario** switch in the top bar to move between the real forecast and the simulated one. The app always labels which one you are looking at.

## Features

**Risk intelligence**
- Live **Open-Meteo** weather and air quality for 7 cities: Hyderabad, Delhi, Lucknow, Amritsar, Patna, Jaipur and Chandigarh.
- One **safety score (0 to 100)** with a full factor-by-factor breakdown: visibility, fog, air quality, rain and wind.
- **Hour-by-hour forecast** and a comparison of 3-hour **shift windows**, with the reason for the best one.
- Data timestamps, a CACHED or LIVE badge, retry on failure, and a warning when data is more than 30 minutes old.

**For the hub manager**
- **Plan & Assign:** check fog, air and cold per area for a shift, then send an order with a bonus to a rider (Lambda and DynamoDB). The rider link can be shared with one tap on WhatsApp.
- **Hub Command Centre:** risk across all cities, orders, and which are open, on the way or completed.
- **Risk Map:** area-level map of conditions, with the rider's position moving on it during the demo ride.
- **Alerts centre** and **Analytics** (history of scores, visibility and AQI over time).
- **Field reports:** per-area condition reports are shown in the hub's area table with who reported and how many minutes ago, and they take priority over the model value.

**For the rider**
- **Rider Safety** page with the current level, plain-language precautions, and a **Hindi / English voice alert** that uses the phone's built-in speech.
- **Accept, reject or pause** an order. A reason is chosen when rejecting (for example "Unsafe conditions (fog)"), and a paused order is marked "Paused: unsafe" for the hub.
- **Location (only if the rider allows it):** the app records where an order was completed, and the hub's delivery alert includes a map link to it. If the rider does not share, the app says "Location not shared".
- **Wallet and levels:** completing an order earns fog bonus points (10 base, plus 5 per km through high-risk areas and 2 per km through caution areas). Levels are Bronze, Silver (50), Gold (150) and Platinum (400). These are demo points, not real money.

## How the safety score works

The score starts at **100**, and a documented penalty is subtracted for each factor.

| Factor | Rule (penalty) |
|---|---|
| Visibility | under 200 m: −50 · under 500 m: −35 · under 1,000 m: −22 · under 2,000 m: −10 · under 4,000 m: −4 |
| Fog (weather code 45 or 48) | −10, only if visibility is 1,000 m or more, so fog is never counted twice |
| Air quality (US AQI) | over 300: −20 · over 200: −15 · over 150: −10 · over 100: −5 |
| PM2.5 (used only if AQI is missing) | over 250: −8 · over 120: −5 · over 60: −2 |
| Rain | over 2.5 mm/h: −8 · over 0.5 mm/h: −4 |
| Wind | over 40 km/h: −8 · over 25 km/h: −4 |
| A missing input | −5, and it is shown as "unavailable", never invented |

**Levels:** 70 or more is lower risk, 40 to 69 is caution, below 40 is high risk. Visibility under 200 m **forces High risk**, and several missing inputs cap the level at Caution.

## Architecture and where AWS fits

```mermaid
flowchart LR
  OM[Open-Meteo<br/>weather + air quality] --> B
  subgraph Browser[Web app on AWS Amplify]
    B[Scoring engine<br/>shift planner, map, alerts, voice]
  end
  B <-->|Plan & Assign<br/>and rider links| L[AWS Lambda<br/>Function URL]
  L <--> D[(Amazon DynamoDB<br/>assignments + answers)]
```

| AWS service | What it does in this project |
|---|---|
| **AWS Amplify** | Hosts the website: the hub screens and the rider pages. |
| **AWS Lambda** (Function URL) | Backend for Plan & Assign. It scores each area for the shift, creates orders and bonuses, and records rider answers. |
| **Amazon DynamoDB** | Table `kohrashift` (partition key `id`) stores every assignment and the rider's accept or reject answer. |

**Backend routes used by the app:** `GET /areas`, `POST /assign`, `GET /assignment`, `POST /respond` and `GET /assignments`.

**Stored in the browser, not on AWS:** the demo orders in the Hub Command Centre, field reports, the rider wallet, analytics history and alerts all live in the browser's local storage. The code also contains an **optional cloud-sync** hook for a second Lambda, but it is **switched off** in this submission.

## Data sources and honest limits

- **Weather and air quality come from the Open-Meteo forecast model.** They are model values, not sensors on every road, and visibility in particular is a forecast value. Nearby areas can receive similar numbers.
- **Demo scenario.** Real forecasts are often clear, so a built-in **Demo scenario** (for example "Dense fog") lets the whole flow be shown. It is always labelled **DEMO**, and demo data is never saved to analytics.
- **Orders, riders and the demo ride are sample data and simulation.** We cannot connect to Swiggy, Zomato or other platforms, and ride progress is not real navigation.
- **Environmental decision support only.** It is not a certified road-safety assessment, and a good score never guarantees safety.
- **Not built:** sign-in, API Gateway, SMS, WhatsApp or push notifications, real payouts, and any AWS AI service (Polly, Bedrock). The Lambda URL is open, which is fine for a prototype but not for production.
- We do not know whether hubs would adopt this. The bonus is a suggestion and the manager decides.

## Run it yourself

**Just the web app (no AWS):** open `index.html` in a browser. Live weather, the shift planner, the map, alerts, the rider page and the demo scenario work without any AWS account. Plan & Assign needs the Lambda below.

**Full version on AWS** (all in one region, we used Asia Pacific (Mumbai)):

1. **DynamoDB:** create a table named `kohrashift` with partition key `id` (String).
2. **Lambda:** create a Python 3.12 function, paste `backend/lambda_function.py`, set the timeout to 20 seconds, and attach the `AmazonDynamoDBFullAccess` policy to its role.
3. **Function URL:** create one with auth type `NONE`, and leave the CORS box unticked because the code sends its own CORS headers.
4. **Website:** open `index.html`, set the `API` constant to your Function URL (no trailing slash), zip the file itself (not the folder), and upload it to **AWS Amplify** with a `.zip` upload.

## Repository layout

```
index.html                  the whole web app (hub screens, rider pages, scoring engine)
backend/lambda_function.py  AWS Lambda backend (Python 3.12)
README.md                   this file
```



## Credits

- Weather and air-quality data by **[Open-Meteo.com](https://open-meteo.com)** (CC BY 4.0).
- Map by **[Leaflet](https://leafletjs.com)** with Esri basemap tiles.
- Typeface: Manrope (SIL Open Font License).
- Thresholds follow the spirit of IMD fog visibility categories and CPCB air-quality bands, simplified for a prototype.
