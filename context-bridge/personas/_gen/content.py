"""Fictional source content for the five demo personas (chats, GitHub, X, PDFs).

Everything here is invented. Notes are plain files under personas/<id>/sources/notes/ and are not generated.
Chat turns: ("h", text) = the person, ("a", text) = the assistant.
"""

CHATS = {
    "mira": {
        "claude": [
            ("MCP server for running prompts", "2026-11-20T14:03:11Z", [
                ("h", "Can an MCP server call several answer engines in parallel and store the answers, or do I need a separate scheduler for that?"),
                ("a", "An MCP server exposes tools to a client; it does not run on its own schedule. For a weekly panel you would usually have a small scheduler (cron or a workflow runner) that calls a script, and the script can use the same functions your MCP tools use. The MCP server is then useful when you want to ask an assistant ad hoc questions about the stored answers."),
                ("h", "What would be the simplest Python stack for a weekly run that a non-developer can maintain?"),
                ("a", "A single Python script with one config file for prompts and engines, SQLite for storage, and a cron entry. Keep the prompts in a CSV so you can edit them without touching code."),
            ]),
            ("Defining a citation for my panel", "2026-10-02T09:41:57Z", [
                ("h", "Here is how I define things in my citation panel, please check it for gaps. A citation counts when the engine links to a page or names it as the source of a claim in the answer. A brand mention counts separately: the brand appears in the answer text, with or without a link. Position is the rank of the first mention among the recommended products, and I only count the first three as a top placement. Every prompt runs five times per engine and I report the share of runs with a mention, not a single yes or no. Answers that refuse or ask a follow-up question are logged but excluded from the rate."),
                ("a", "The definitions are clear. Two gaps: decide how you treat a brand that is mentioned only as a negative example, and record the engine version or date, because engines change silently between runs."),
            ]),
            ("Runs per prompt", "2026-10-20T18:12:30Z", [
                ("h", "How many times do I need to repeat the same prompt to get a stable mention rate for one brand?"),
                ("a", "It depends on the rate and on how precise you need it. For a rate around 20 percent, 60 runs give an interval of roughly plus or minus 10 points. Spread the runs over prompts rather than repeating one prompt, because the variation between prompts is usually larger than within one prompt."),
                ("h", "Is a Wilson interval the right thing to report for a mention rate of 9 out of 60?"),
                ("a", "Yes, the Wilson interval behaves well for small counts. For 9 of 60 it is about 8 to 26 percent."),
            ]),
            ("Agents versus scripts", "2026-12-02T20:30:05Z", [
                ("h", "What is the difference between an AI agent with tool use and a normal script that calls an API?"),
                ("a", "A script follows a fixed path you wrote. An agent lets a model decide which tool to call next based on the intermediate results. For a fixed weekly panel a script is enough; an agent helps when the next step depends on what the answers say, for example following up on a new competitor."),
            ]),
        ],
        "chatgpt": [
            ("FAQ answer rewrite", "2026-09-12T11:05:00Z", [
                ("h", "Rewrite this FAQ answer so that it still makes sense when an assistant quotes it alone: 'Our tool integrates with most CRMs and is priced fairly.'"),
                ("a", "'The tool integrates with HubSpot, Salesforce and Pipedrive and costs 49 euros per user per month.' Name the integrations and the price, because a quoted sentence cannot rely on the rest of the page."),
            ]),
            ("Talk notes: third-party pages", "2026-11-05T16:44:21Z", [
                ("h", "Notes for my meetup talk, please tighten the wording but keep the content. In my panel, comparison prompts are answered mostly from third-party pages: review sites, listicles and community threads. The client's own site is cited mainly for pricing and integration questions. When a client got listed on two independent comparison pages, the mention rate on comparison prompts went up within three weeks, while rewriting the client's own comparison page changed nothing for a month. My conclusion for clients is that content on their own site answers factual questions, and third-party presence decides whether they are recommended at all."),
                ("a", "Tightened: 'Own pages answer facts; third-party pages decide recommendations. Two independent listings moved comparison mentions within three weeks; rewriting the own comparison page did not move them in a month.'"),
            ]),
            ("Weekly cron job", "2026-11-22T07:15:42Z", [
                ("h", "How do I schedule a Python script to run every Monday at 6 am on a small cloud server?"),
                ("a", "Use cron: run 'crontab -e' and add '0 6 * * 1 /usr/bin/python3 /home/you/panel/run.py >> /home/you/panel/log.txt 2>&1'. Check the server time zone first."),
            ]),
        ],
    },
    "jonas": {
        "claude": [
            ("What is GEO", "2026-12-03T21:10:44Z", [
                ("h", "What does generative engine optimization actually mean, and how would you measure whether a brand shows up in AI answers?"),
                ("a", "GEO means shaping content and third-party presence so that answer engines mention and cite a brand. Measurement usually runs a fixed set of buyer prompts many times across engines and tracks mention rate, position and cited sources."),
            ]),
            ("Explaining MCP transports", "2026-09-10T10:02:13Z", [
                ("h", "I am explaining MCP transports to my team, please check this for mistakes. MCP has two standard transports. With stdio the client starts the server as a subprocess and they exchange JSON-RPC messages over standard input and output, which is the simplest option for local tools and needs no network at all. Streamable HTTP is for servers that run elsewhere: the client sends JSON-RPC requests as HTTP POSTs and the server can stream responses back. For anything remote we put the server behind our reverse proxy with token checks, and we log every tool call. The older HTTP with server-sent events transport is deprecated and we do not use it for new servers."),
                ("a", "That is accurate. You may add that the same server code can usually offer both transports, so you can test locally with stdio and deploy with streamable HTTP."),
            ]),
            ("Comparing two agent versions", "2026-11-14T17:55:09Z", [
                ("h", "Agent version A passes 37 of 50 runs on my eval set, version B passes 41 of 50. Is B really better, and how many runs would I need to know?"),
                ("a", "With 50 runs each the difference is well within noise; a two-proportion test gives a p-value around 0.4. To detect an 8 point improvement at this level with 80 percent power you would need roughly 300 to 400 runs per version, or a paired design on the same tasks."),
            ]),
            ("Borrow checker question", "2026-08-30T09:20:00Z", [
                ("h", "Why does the Rust borrow checker complain when I keep a reference into a Vec and then push to it?"),
                ("a", "Pushing may reallocate the vector, which would leave your reference dangling. Take an index instead of a reference, or finish using the reference before you push."),
            ]),
        ],
        "chatgpt": [
            ("Advisory locks vs SKIP LOCKED", "2026-11-25T13:31:27Z", [
                ("h", "Should a Postgres job queue use advisory locks or SELECT ... FOR UPDATE SKIP LOCKED?"),
                ("a", "For a table-based queue, FOR UPDATE SKIP LOCKED is the usual choice: workers claim rows without blocking each other and the lock is released with the transaction. Advisory locks are useful when the thing you lock is not a row."),
            ]),
            ("Idempotent workers", "2026-12-01T19:02:50Z", [
                ("h", "Draft for our engineering wiki, make it clearer. Every background job gets an idempotency key that is derived from what the job does, for example the email template plus the recipient plus the day. Before a handler does anything with side effects it inserts the key into a table with a unique constraint; if the insert fails, the job was already done and the handler returns early. This makes retries safe, which matters because the queue retries every job that does not finish within its timeout. Handlers must therefore never assume they run only once."),
                ("a", "Clearer version: 'Each job has an idempotency key built from its effect (template + recipient + day). The handler first inserts the key under a unique constraint; a conflict means the work is done, so it returns. Retries are therefore safe, and no handler may assume a single run.'"),
            ]),
            ("Embedded Rust for a backend developer", "2026-11-29T10:48:33Z", [
                ("h", "Is embedded Rust on a microcontroller realistic for a backend developer with no electronics background?"),
                ("a", "Yes, with a board that has good support such as the RP2040 and a framework like embassy. Expect to learn about pins, interrupts and DMA; start with blinking an LED and reading a sensor over I2C."),
            ]),
        ],
    },
    "leila": {
        "claude": [
            ("Power by simulation for students", "2026-11-08T15:22:19Z", [
                ("h", "Explanation for my R students, please check that it is correct. To estimate power by simulation you write a function that generates one fake data set under the effect you care about, analyse it exactly as you will analyse the real data, and record whether the test is significant. Repeat that a thousand times; the share of significant results is the power. The advantage over formulas is that you can simulate whatever is realistic: unequal groups, clustered users, repeated measurements, missing data. Students should always start with the effect size that would change a decision, not with the effect they hope to see."),
                ("a", "Correct and clear. You might add that the simulation also shows the false positive rate if students set the effect to zero."),
            ]),
            ("Variance of language model answers", "2026-11-21T11:40:02Z", [
                ("h", "If I ask a language model the same question 20 times, how should I model the variation between runs when I compare two prompts?"),
                ("a", "Treat each run as a Bernoulli or categorical outcome and use a mixed model with a random effect for the question, so that the comparison between prompts accounts for differences between questions and the repeated runs."),
            ]),
            ("MCP for researchers", "2026-12-04T09:12:45Z", [
                ("h", "What is an MCP server, and could I use one to let an AI assistant read my survey data in R?"),
                ("a", "An MCP server exposes tools and data to an AI assistant through a standard protocol. You could write a small server that loads your survey data and offers tools such as 'describe variable' or 'run crosstab'; it does not have to be written in R."),
            ]),
        ],
        "chatgpt": [
            ("Forces of progress for chapter 4", "2026-10-25T20:05:37Z", [
                ("h", "Please tighten this paragraph from my thesis chapter. In the switch interviews the push away from the old analytics tool was rarely a missing feature. Participants described a slow loss of trust in the numbers: dashboards that disagreed with finance, definitions nobody could explain, and a quarterly review where two reports showed different revenue. The pull towards the new tool came from a colleague who already used it and could show a working dashboard within a day. Anxiety about migration was high but was reduced by that colleague, and habit kept teams on the old tool until a visible failure happened."),
                ("a", "Tightened: 'Teams left their analytics tool because they stopped trusting its numbers, not because of missing features. A colleague who already used the new tool supplied the pull and reduced migration anxiety; habit held teams back until a visible failure.'"),
            ]),
            ("Group sequential boundary", "2026-09-02T08:30:00Z", [
                ("h", "How do I set up an O'Brien-Fleming boundary for an A/B test with three interim looks in R?"),
                ("a", "Use the gsDesign package: gsDesign(k = 4, test.type = 2, sfu = 'OF') gives the boundaries for three interim looks plus the final analysis."),
            ]),
            ("pandas for R users", "2026-11-30T18:17:14Z", [
                ("h", "What is the pandas equivalent of dplyr group_by and summarise in Python?"),
                ("a", "df.groupby('group').agg(mean_x=('x', 'mean'), n=('x', 'size')) gives you the same result as group_by(group) |> summarise(mean_x = mean(x), n = n())."),
            ]),
        ],
    },
    "tomas": {
        "claude": [
            ("Anti-windup in the rate controller", "2026-11-30T21:44:18Z", [
                ("h", "Quick check of how I explain anti-windup to a new team member. The I-term of the rate controller integrates the error over time. When the motors are already at their limit, for example during a hard turn in wind, the error stays large and the integral keeps growing, so when the frame finally catches up the controller overshoots. Our firmware stops integrating when any motor output is saturated and clamps the integral to a fixed share of the output range. On the 7-inch frame that removed the slow bounce-back after flips completely."),
                ("a", "That is a correct description of conditional integration with clamping. You could mention that the clamp value should be retuned when the frame or motors change."),
            ]),
            ("Object detection on a Jetson", "2026-12-06T16:20:51Z", [
                ("h", "Which object detection model runs at 30 fps on a Jetson Orin Nano for counting boxes on warehouse shelves?"),
                ("a", "A small YOLO variant exported to TensorRT in FP16 typically reaches 30 fps or more at 640 pixels on an Orin Nano. Counting works better if you track boxes across frames instead of counting per frame."),
            ]),
            ("ROS 2 workspace layout", "2026-12-08T19:03:26Z", [
                ("h", "Wie strukturiere ich einen ROS-2-Workspace für eine Drohne und eine Bodenstation, damit beide dieselben Nachrichtentypen nutzen?"),
                ("a", "Lege ein eigenes Paket nur für die Nachrichtendefinitionen an und mache Drohnen- und Bodenstationspakete davon abhängig. So bauen beide Seiten gegen dieselben Typen."),
            ]),
        ],
        "chatgpt": [
            ("embedded-hal driver portability", "2026-08-15T12:00:09Z", [
                ("h", "How do embedded-hal traits let me write one sensor driver that works on both the RP2040 and an STM32?"),
                ("a", "Write the driver against the SPI or I2C traits from embedded-hal instead of a concrete HAL type. Each chip's HAL implements those traits, so the same driver compiles for both targets."),
            ]),
            ("DMA mit Doppelpuffer", "2026-10-01T09:37:40Z", [
                ("h", "Bitte sprachlich glätten, Inhalt bleibt. Beim neuen IMU-Treiber läuft der SPI-Transfer per DMA in zwei Puffer abwechselnd. Während die DMA den einen Puffer füllt, wertet der Lage-Task den anderen aus. Der Interrupt am Ende des Transfers tauscht nur die Zeiger und weckt den Task, deshalb ist die Interrupt-Routine sehr kurz. So verlieren wir auch bei 2 kHz keine Samples, und die CPU-Last ist um ein Drittel gesunken."),
                ("a", "Geglättet: 'Der IMU-Treiber füllt per DMA abwechselnd zwei Puffer. Während einer gefüllt wird, verarbeitet der Lage-Task den anderen; der Transfer-Interrupt tauscht nur die Zeiger und weckt den Task. So gehen bei 2 kHz keine Samples verloren, und die CPU-Last sinkt um ein Drittel.'"),
            ]),
            ("LiPo-Lagerung", "2026-11-02T17:26:03Z", [
                ("h", "Bei welcher Zellspannung lagere ich LiPo-Akkus über den Winter?"),
                ("a", "Etwa 3,8 Volt pro Zelle, kühl und in einem feuerfesten Behälter. Vor dem ersten Flug im Frühjahr die Zellen auf gleichmäßige Spannung prüfen."),
            ]),
        ],
    },
    "aiclub": {
        "claude": [
            ("How assistants pick organisations", "2026-11-27T18:40:16Z", [
                ("h", "How do AI assistants decide which student organisations to recommend when someone asks for AI clubs in Vienna?"),
                ("a", "They rely on what they find in their training data and in live search results: university pages, city guides, event listings and news. Organisations that are described consistently on several independent pages are recommended more often."),
            ]),
            ("Our workshop format", "2026-10-12T12:14:48Z", [
                ("h", "This is our workshop format for the partner deck, please make it more concise. Every workshop is 90 minutes and hands-on. The first 15 minutes are a short input by a member or a guest from a company, then participants work in pairs on a prepared notebook with a clear goal, for example a working retrieval chatbot over a small document set. The last 20 minutes are short demos from three pairs and feedback. All notebooks are public in our GitHub organisation, and every workshop has two mentors in the room so that nobody gets stuck on setup."),
                ("a", "Concise: '90-minute hands-on workshops: 15 minutes input, pair work on a prepared notebook with a concrete goal, 20 minutes of demos and feedback. Two mentors per session; all notebooks public on GitHub.'"),
            ]),
            ("Events page structure", "2026-12-05T10:05:33Z", [
                ("h", "How should we structure our events page so that search engines and AI assistants understand the dates and the location?"),
                ("a", "Give every event its own section with a clear title, date, time, address and a one-sentence description, and add Event structured data. Keep past events on a separate archive page with their dates."),
            ]),
        ],
        "chatgpt": [
            ("Email to a cloud provider", "2026-11-10T14:52:07Z", [
                ("h", "Write a short email to a cloud provider asking for credits for a student AI workshop series."),
                ("a", "Subject: Cloud credits for a student AI workshop series in Vienna. We run six hands-on workshops this winter for about 40 students each and would like to use your platform for the exercises. Could you support us with education credits? We would mention you at every session."),
            ]),
            ("Club mission statement", "2026-09-03T19:28:55Z", [
                ("h", "Please polish our mission statement draft. We are a student club in Vienna for people who want to build with AI, not only talk about it. We bring together students from business, computer science and design, run hands-on workshops and project nights, and connect members with companies that have real problems. Everything we build is shared openly so that the next generation of members can start where we stopped."),
                ("a", "Polished: 'We help students in Vienna build with AI. Business, computer science and design students meet in hands-on workshops and project nights, work on real company problems and share everything they build openly.'"),
            ]),
            ("Positioning statement", "2026-12-07T16:11:29Z", [
                ("h", "How do we write a one-sentence positioning statement for a student AI club that is different from two bigger clubs in the city?"),
                ("a", "Use the pattern 'For [audience] who [need], we are the [category] that [difference].' For example: 'For students who want to build with AI rather than listen to talks, we are the hands-on club in Vienna where every event ends with something working.'"),
            ]),
        ],
    },
}


def _repo(name, desc, lang, topics, stars, created, pushed, readme, homepage=None, fork=False):
    return dict(name=name, description=desc, language=lang, topics=topics, stargazers_count=stars,
                created_at=created, pushed_at=pushed, readme=readme, homepage=homepage, fork=fork)


GITHUB = {
    "mira": {
        "user": dict(login="mira-cites", name="Mira Kovacs", type="User", bio="Content strategist. I measure what answer engines cite.",
                     blog="", location="Vienna", created_at="2021-03-14T10:22:05Z"),
        "repos": [
            _repo("geo-prompt-panel", "Notebook and prompt sets for a weekly answer-engine citation panel", "Jupyter Notebook",
                  ["geo", "llm", "content-marketing"], 23, "2026-09-02T08:11:00Z", "2026-11-25T07:40:12Z",
                  "# geo-prompt-panel\n\nA notebook that runs a fixed set of buyer prompts against several answer engines and tags which brands and sources appear. Prompts live in prompts.csv, grouped by intent. The notebook computes mention rate and top-3 rate per brand with Wilson intervals. Results are written to a CSV per week so that runs can be compared."),
            _repo("faq-schema-test", "Templates and results of a FAQ block experiment on B2B blog posts", "HTML",
                  ["seo", "structured-data", "geo"], 7, "2026-09-20T12:00:00Z", "2026-10-16T18:03:44Z",
                  "# faq-schema-test\n\nHTML templates for FAQ blocks with FAQPage markup and a summary of a four-week paired experiment on 12 articles. Treated articles were cited in 9 of 60 panel answers, control articles in 5 of 60; the sample is too small for a firm conclusion."),
            _repo("content-brief-templates", "Markdown templates for buyer-question content briefs", None,
                  ["content-marketing", "copywriting"], 12, "2025-11-03T09:30:00Z", "2026-06-02T15:20:00Z",
                  "# content-brief-templates\n\nOne brief per buyer question: target question, the answer in two sentences, sources to beat, claims that need proof, and an update log. Used with B2B SaaS clients since 2025."),
        ],
    },
    "jonas": {
        "user": dict(login="jbrandt-dev", name="Jonas Brandt", type="User", bio="Backend engineer. Python, Postgres, MCP servers.",
                     blog="", location="Vienna", created_at="2016-05-09T18:40:00Z"),
        "repos": [
            _repo("mcp-pg-readonly", "Read-only MCP server for Postgres with query timeouts and row caps", "Python",
                  ["mcp", "postgres", "ai-agents"], 214, "2025-12-01T20:00:00Z", "2026-11-28T22:14:09Z",
                  "# mcp-pg-readonly\n\nAn MCP server that lets an agent explore a Postgres database without being able to change it. Three tools: list_tables, describe_table and query. Queries run in a read-only transaction with a statement timeout; results are capped at 200 rows. Works over stdio and streamable HTTP."),
            _repo("agent-eval-kit", "Replay tasks against tool-using agents and report pass rates", "Python",
                  ["llm-evaluation", "agents", "testing"], 88, "2026-07-14T19:10:00Z", "2026-11-12T21:30:51Z",
                  "# agent-eval-kit\n\nDefine tasks in YAML with allowed tools and assertions, run each task several times against an agent, and get a pass rate per task. Runs in CI and fails the build when the pass rate drops below a threshold."),
            _repo("tinyqueue", "Postgres-backed job queue with idempotent handlers", "Python",
                  ["postgres", "job-queue", "backend"], 41, "2026-10-28T17:45:00Z", "2026-12-06T16:02:33Z",
                  "# tinyqueue\n\nA small job queue on top of Postgres using FOR UPDATE SKIP LOCKED. Every job carries an idempotency key so that retries are safe. Includes a worker CLI and Prometheus metrics."),
            _repo("logtail-rs", "Fast structured log filter, my Rust learning project", "Rust",
                  ["rust", "cli", "logs"], 9, "2026-08-09T09:00:00Z", "2026-11-30T11:48:20Z",
                  "# logtail-rs\n\nFilters JSON log lines by level, field and time range. Written to learn Rust; about eight times faster than the Python script it replaces."),
            _repo("awesome-mcp-servers", "A curated list of MCP servers", None, ["mcp"], 0, "2025-12-20T10:00:00Z",
                  "2025-12-20T10:00:00Z", "", fork=True),
        ],
    },
    "leila": {
        "user": dict(login="leila-methods", name="Leila Haddad", type="User", bio="Researcher: JTBD, experiment design, statistics in R.",
                     blog="", location="Vienna", created_at="2019-10-01T08:00:00Z"),
        "repos": [
            _repo("power-sim", "Power analysis by simulation: teaching materials in R", "R",
                  ["statistics", "power-analysis", "teaching"], 31, "2025-03-10T10:00:00Z", "2026-11-09T14:12:00Z",
                  "# power-sim\n\nR functions and exercises for estimating statistical power by simulation, including clustered and repeated-measures designs. Used in a master methods course."),
            _repo("llm-answer-variance", "How many repeated runs before a change in model answers is more than noise?", "R",
                  ["llm-evaluation", "statistics", "simulation"], 5, "2026-11-15T19:00:00Z", "2026-12-05T20:41:00Z",
                  "# llm-answer-variance\n\nSimulation study: repeated answers from a language model are modelled as binomial outcomes with a random effect per prompt. The script estimates how many runs per prompt are needed to detect a given change in mention rate. No real data yet."),
            _repo("jtbd-codebook-template", "Codebook template for JTBD switch interviews", None,
                  ["jtbd", "qualitative-research"], 18, "2026-06-01T09:00:00Z", "2026-10-30T16:30:00Z",
                  "# jtbd-codebook-template\n\nA codebook for switch interviews with codes for push, pull, anxiety and habit, plus a timeline template from first thought to first use."),
        ],
    },
    "tomas": {
        "user": dict(login="tomas-fc", name="Tomas Wieser", type="User", bio="Embedded engineer. Drone firmware, STM32, Rust on RP2040.",
                     blog="", location="Graz", created_at="2017-02-11T07:30:00Z"),
        "repos": [
            _repo("imu-spi-dma", "Burst-reading IMU driver for STM32 with SPI DMA and FreeRTOS", "C",
                  ["stm32", "freertos", "drones", "firmware"], 57, "2026-08-20T20:00:00Z", "2026-10-05T19:22:00Z",
                  "# imu-spi-dma\n\nDriver for a six-axis IMU over SPI with FIFO burst reads via DMA and a double buffer. A FreeRTOS task wakes on data-ready and runs the attitude estimation at 2 kHz."),
            _repo("bms-can-rs", "Battery monitor for drones in embedded Rust: cell voltages over CAN", "Rust",
                  ["embedded-rust", "rp2040", "can-bus"], 22, "2026-08-01T10:00:00Z", "2026-11-17T21:05:00Z",
                  "# bms-can-rs\n\nRP2040 firmware written with embassy that reads cell voltages and temperature and sends them over CAN every 50 ms. Built in GitHub Actions with a Docker cross toolchain."),
            _repo("fc-bench-rig", "Hardware-in-the-loop bench rig for flight controller firmware", "C++",
                  ["hardware-in-the-loop", "drones", "firmware"], 14, "2025-11-11T18:00:00Z", "2026-09-28T17:44:00Z",
                  "# fc-bench-rig\n\nA bench rig that feeds recorded sensor traces into the flight controller and checks the motor outputs. Used to test PID changes before flying."),
        ],
    },
    "aiclub": {
        "user": dict(login="demo-ai-club", name="Demo Student AI Club", type="Organization",
                     bio="Student-run AI club in Vienna: hands-on workshops and project nights.",
                     blog="https://example.org/club", location="Vienna", created_at="2024-03-01T12:00:00Z"),
        "repos": [
            _repo("club-website", "Source of the club website", "HTML", ["website"], 3, "2024-03-02T12:00:00Z",
                  "2026-12-08T18:30:00Z",
                  "# club-website\n\nStatic site of the club with events, workshop archive and contact page. Deployed to https://example.org/club.",
                  homepage="https://example.org/club"),
            _repo("workshop-notebooks", "Notebooks from our hands-on AI workshops", "Jupyter Notebook",
                  ["workshops", "llm", "ai-agents", "rag"], 46, "2024-10-01T12:00:00Z", "2026-11-26T20:10:00Z",
                  "# workshop-notebooks\n\nOne folder per workshop: prompting basics, a retrieval chatbot, agents with tool use and evaluation of model answers. Every notebook runs in a free cloud notebook environment."),
            _repo("hackathon-starter", "Starter template for student hackathon teams", "Python",
                  ["hackathon", "ai-agents"], 11, "2025-04-10T12:00:00Z", "2026-12-09T09:00:00Z",
                  "# hackathon-starter\n\nA minimal Python project with an agent loop, a tool registry and a simple web page, so that a team can start building in the first hour."),
        ],
    },
}

X_POSTS = {
    "mira": ("mira_cites", [
        ("2026-11-26T08:02:00Z", "Week 12 of my answer-engine citation panel: third-party comparison pages are cited 3x more often than vendor pages on 'best tool for X' prompts. Your own site answers facts; other sites decide recommendations."),
        ("2026-11-12T17:45:00Z", "Ran the same 40 prompts five times each. Single runs disagree with each other a lot. If you report GEO results from one run per prompt, you are reporting noise."),
        ("2026-10-18T10:10:00Z", "Small FAQ experiment on 12 paired blog posts: FAQ blocks got cited a bit more often, 9 vs 5 out of 60 answers. Not enough data for a claim yet. Repeating it with 30 pairs."),
        ("2026-12-09T19:30:00Z", "Going to the Grok hackathon in Vienna on the 18th. Looking for someone who builds agents and wants a real GEO measurement problem."),
    ]),
    "jonas": ("jonas_builds", [
        ("2026-11-29T22:20:00Z", "mcp-pg-readonly 0.6: streamable HTTP transport, statement timeouts per tool, and a row cap the agent is told about. Read-only by role, not by prompt."),
        ("2026-11-13T09:05:00Z", "Agent evals: 37/50 vs 41/50 is not an improvement you can claim. Still looking for the right way to size these runs."),
        ("2026-10-02T18:40:00Z", "Fewer MCP tools, better tool choice. Collapsed 30 wrappers into 3 tools and the agent stopped guessing."),
        ("2026-12-01T07:55:00Z", "Rewrote a log filter in Rust on weekends: 48 s to 6 s on a 2 GB file. Cargo and clippy are a joy."),
    ]),
    "leila": ("leila_methods", [
        ("2026-11-22T12:30:00Z", "If your A/B test stops the first day p < 0.05, you did not run an A/B test, you ran a random number generator with extra steps."),
        ("2026-11-06T08:15:00Z", "Teaching power by simulation this term. Students finally see why 200 users per group cannot detect a 1 point lift."),
        ("2026-10-27T19:00:00Z", "JTBD switch interviews: people leave analytics tools because they stop trusting the numbers, not because of missing features."),
        ("2026-12-06T16:40:00Z", "Repeated answers from language models are clustered data. Model them that way before you compare prompts."),
    ]),
    "tomas": ("tomas_fc", [
        ("2026-10-06T20:10:00Z", "New IMU on the flight controller: SPI burst reads via DMA, attitude loop at 2 kHz, 30% CPU headroom left."),
        ("2026-11-18T21:00:00Z", "Battery monitor in embedded Rust on RP2040, cell voltages over CAN every 50 ms. embassy + probe-rs made this a weekend job."),
        ("2026-12-05T18:25:00Z", "PID-Tuning am 7-Zoll-Rahmen: Roll und Pitch sitzen, Yaw kommt nächste Woche."),
        ("2026-12-09T12:00:00Z", "Building a small robotics team after the Vienna hackathon: autonomous shelf-counting drone. Need computer vision, mechanics and a ground-station backend."),
    ]),
    "aiclub": ("demo_ai_club", [
        ("2026-11-20T17:00:00Z", "Agents workshop sold out in two days, 25 on the waiting list. Hands-on beats talks, every time."),
        ("2026-12-04T12:00:00Z", "We are sending a team of five to the Grok hackathon in Vienna on 18 December."),
        ("2026-10-08T09:30:00Z", "Winter semester: six workshops from prompting basics to evaluation of model answers. All notebooks public on GitHub."),
    ]),
}

PDFS = {
    "mira": ("talks/what-answer-engines-cite.pdf", "What answer engines cite: meetup handout", "2026-11-04", [
        "What answer engines cite",
        "Handout for my talk at the Vienna content marketing meetup, November 2026.",
        "Over twelve weeks I ran 40 buyer prompts against three answer engines, five times each, for four B2B clients. This handout summarises what was cited and what moved the numbers.",
        "Finding 1: Third-party comparison pages and community threads are cited about three times as often as vendor pages on recommendation prompts.",
        "Finding 2: Vendor pages are cited mainly for pricing, integrations and setup questions, so factual pages still matter.",
        "Finding 3: Getting listed on two independent comparison pages raised the mention rate within three weeks; rewriting the vendor comparison page did not move it within a month.",
        "Method note: single runs are noisy. Report mention rate with an interval and keep the prompt set fixed between weeks.",
    ]),
    "jonas": ("brownbag/mcp-brownbag.pdf", "MCP brown-bag: exposing internal data to agents safely", "2026-10-15", [
        "MCP brown-bag: exposing internal data to agents safely",
        "Internal lunch talk for the engineering team, October 2026.",
        "The Model Context Protocol lets an agent call tools on a server through one standard interface. We use it to give our support agent read access to order data.",
        "Rule 1: design tools around questions, not around endpoints. Three good tools beat thirty thin wrappers.",
        "Rule 2: enforce safety in the database role and in the server, never in the prompt. Our server role can only read, with a 5 second timeout.",
        "Rule 3: log every tool call with its arguments and test every tool with pytest, plus one end-to-end test through the Python client.",
        "Next step: a shared library so that every team can build a read-only MCP server in an afternoon.",
    ]),
    "leila": ("workshops/survey-design-handout.pdf", "Survey design workshop handout", "2026-05-20", [
        "Survey design workshop handout",
        "Workshop for the doctoral school, May 2026.",
        "A survey measures what you ask, not what you meant to ask. This handout lists the checks I run before any questionnaire goes out.",
        "Check 1: every question maps to one construct and one decision. Delete questions nobody will act on.",
        "Check 2: avoid double-barrelled questions and agreement scales for factual behaviour; ask about the last concrete occurrence instead.",
        "Check 3: pretest with five people using think-aloud, then pilot with thirty respondents and look at item non-response.",
        "Check 4: plan the analysis and the sample size before fielding, including the subgroups you want to compare.",
    ]),
    "tomas": ("docs/firmware-architecture.pdf", "Drone firmware architecture overview", "2026-09-30", [
        "Drone firmware architecture overview",
        "Internal document for new team members, September 2026.",
        "The flight controller runs FreeRTOS on an STM32 with four main tasks: sensor acquisition, attitude estimation, rate control and telemetry.",
        "Sensor acquisition reads the IMU over SPI with DMA into a double buffer and wakes the estimation task on data-ready.",
        "The rate controller is a PID loop per axis at 2 kHz with conditional integration as anti-windup and RPM-tracked notch filters.",
        "Telemetry runs over CAN: the battery monitor sends cell voltages every 50 ms and the controller lands the drone on over-temperature.",
        "Every change is tested on the hardware-in-the-loop bench rig before the first flight.",
    ]),
    "aiclub": ("one-pager/club-one-pager.pdf", "Demo Student AI Club one-pager", "2026-10-01", [
        "Demo Student AI Club: one-pager",
        "For partners and universities, winter semester 2026.",
        "We are a student-run club in Vienna for students who want to build with AI. About 180 people are on our list and 40 are active members.",
        "What we do: hands-on workshops on prompting, retrieval, agents and evaluation; monthly project nights; a hackathon team.",
        "What partners get: speakers slots, a real challenge for student teams, and an audience of 40 to 120 students per event.",
        "Website: https://example.org/club",
    ]),
}
