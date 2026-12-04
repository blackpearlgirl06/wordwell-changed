# Wordwell API

A successful email-and-password sign-in sets an HTTP-only session cookie. User IDs sent as headers do not authenticate requests. Endpoints return JSON, and failed requests return a FastAPI `detail`.

- `POST /auth/register` accepts `{name,email,password,role,teacher_code?}`. Choose `student` or `teacher`. Teacher registration creates a class and a code. A student can join a class during registration with a valid teacher code.
- `POST /auth/login` accepts `{email,password}`; `GET /auth/me` returns the authenticated profile; `POST /auth/logout` revokes the session.
- `POST /classes/join` accepts `{code}`, unlocks Homework, and copies existing assignments into the learner’s vocabulary.
- `GET /me/words?filter=`: list of `{lemma,source,status,exposures,correct_streak,next_check_at,meaning,last_result,reading_count}`.
- `POST /me/words` accepts `{lemma,meaning?,confirm_spelling?}`. Returns the word, or `{suggestion}` before saving a possible typo.
- `GET /topics?mode=homework&words=brain&words=memory`: `{focus_words,topics:[{topic,count}],message?}`.
- `POST /plans` accepts `{mode,topic,focus_words}`; `GET /plans/current?mode=homework` resumes. Both return `{id,mode,topic,focus_words,cycle,in_cycle,allowed_levels,state,reading,quiz?,rotation?,notice?}`. `state` is `reading|quiz|need_topic`; `in_cycle` is number completed in this cycle.
- `GET /readings/{id}?plan=`: `{id,title,topic,cefr_level,paragraphs,spans:[{id,lemma,paragraph,start,end}],focus_words,part,parts,attribution,source_url,license,reason,article_number}`.
- `POST /readings/{id}/finish` accepts `{plan_id,rating}`, with `rating` equal to `Easy|Good|Hard`; returns updated plan.
- `GET /gloss?reading=&span=`: `{russian,origin}`.
- `POST /lookups` accepts `{reading_id,paragraph,start,end}`; returns `{lemma,russian,origin}`.
- `POST /plans/{id}/quiz`: `{id,items:[{id,word,kind,options,submitted,result?}]}`. No answers before submission.
- `POST /quiz-items/{id}/answer` accepts `{answer}`; returns `{correct,feedback,expected,status,submitted}`.
- `POST /quizzes/{id}/complete`: updated plan with `rotation:{removed,added,reason}`. Either word may be null.
- `POST /plans/{id}/confirm-focus` saves a suggested replacement. Choosing another category can continue with the unchanged group.
- `POST /classes/{id}/words` accepts `{words}` comma-separated, returns `{added,words}`.
- `GET /classes/{id}/students`: `[{id,name,level,stages:{learning,recognized,recalled,mastered}}]`.
- `GET /classes/{id}/students/{sid}`: `{student,words,recent_activity}` scoped to assigned words and homework.
- `GET /classes/{id}/leaderboard?period=weekly`: `{visible,entries:[{id,name,points}]}`.
- Use the class ID on the current teacher or student profile. New accounts have no example learner progress.
