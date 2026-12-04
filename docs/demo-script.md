# Wordwell demo script

About 6-8 minutes. Every step was tested on the demo classroom.

## Before you present

- Open the demo link **3 minutes early**. The free Render plan sleeps after 15 minutes without visitors, and the first visit then takes about a minute while it starts and rebuilds the demo.
- Every start gives a clean demo. To reset after a rehearsal, restart the service in the Render dashboard.
- To switch person during the demo: **Sign out**, then click the next demo account on the login page.
- Demo accounts also work with a normal login: `teacher@wordwell-demo.com`, `aziza@wordwell-demo.com`, `javohir@wordwell-demo.com`, password `wordwell-demo`.

## 1. Landing page (20 s)

"Wordwell teaches vocabulary through real articles. A teacher assigns words, and each student reads articles that contain those words, at their own level."

## 2. Teacher: Malika Karimova (1 min)

1. Click **Malika Karimova**.
2. **Class code WORDWELL**: students join the class with it.
3. **Students**: each student's words by stage (Learning, Recognized, Recalled, Mastered). Click **View progress** next to Aziza.
4. **Leaderboard**: points for reading and correct answers.
5. Live: in **Assign vocabulary** type `resilience` and click **Assign words**. Every student gets it right away, already translated (устойчивость).

## 3. Aziza: a student halfway through (1.5 min)

1. Sign out, click **Aziza**.
2. **Overview**: articles finished, words by stage.
3. **My vocabulary**: every word with its Russian meaning and a **Homework** or **Personal** tag.
4. **Read & learn → Homework**: she continues where she stopped, article 2 of 3. Point at **Why this article**: it contains all three of her focus words.
5. Tap a highlighted word: its translation appears.
6. Say: "Aziza rated her articles mostly Easy, so the app moved her reading level from B1 to B2, and she now gets slightly harder articles."
7. **My progress** and **Leaderboard**: she is first.

## 4. Javohir: the full flow live (2-3 min)

1. Sign out, click **Javohir**.
2. **Read & learn → Homework**. The app already suggests **behavior, brain, memory**. Click **Find categories**.
3. Each category shows which focus words its articles contain. Click **Psychology**.
4. The article contains all three words (see **Why this article**). Tap **brain** to show мозг.
5. Choose **Easy / Good / Hard** and click **Finish reading**. Say: "This rating adjusts the level of the next articles." Repeat for articles 2 and 3, or just finish them quickly.
6. **Vocabulary check**: answer all questions, then one **Check answers** button. The results show every answer and the correct one.
7. Mention **Leave for now** (do the check later) and **Skip this check** (start a new set).

## 5. Live online search (1 min)

1. As Javohir: **My vocabulary → + Add word**, type `glacier`, click **Add word**. The Russian meaning is looked up online.
2. Click **Find articles** next to it. Wordwell finds articles online: Global Voices first, then Simple English Wikipedia, with full credit lines ("Excerpt from…").
3. `glacier`, `recycle` and `telescope` were searched when the demo started, so they open instantly.
4. Spelling help: add `memmory` or `resiliance` and the app asks "Did you mean…?".
5. If the venue's internet fails: add `photosynthesis`, which is in the built-in library.

## Questions you may get

- **Where do the articles come from?** 300 checked articles from Simple English Wikipedia, Frontiers for Young Minds and Global Voices, all under Creative Commons licenses with credit. New words are searched live on Global Voices and Simple English Wikipedia.
- **How are articles chosen?** Articles with all the focus words come first, then the best fit for the student's level, a proper length (about 350 words), and simple sentences. Very dense or technical pages are filtered out.
- **How does it adapt?** Easy, Good and Hard ratings move each student's reading level. Two consistent ratings change it, a single one does not. After a Hard rating, the next article is never harder.
- **How does it help remember?** Words move from Learning to Recognized (choose the meaning), Recalled (type the meaning) and Mastered (checks again after 7, 14 and 30 days).
- **Translations?** A built-in Russian glossary with context rules, Wiktionary for other words, and an optional AI translator.

## Backup: run it on a laptop

```sh
python -m pip install -r requirements-runtime.txt
python -m backend.demo --fresh
WORDWELL_DEMO=1 python -m uvicorn backend.main:app --port 3000
```

On Windows PowerShell run `$env:WORDWELL_DEMO="1"` before the last line (and drop `WORDWELL_DEMO=1` from it). Then open http://127.0.0.1:3000.
