"""End-to-end tests for the DP27 History practice app (Playwright + pytest).

Run: pytest tests --browser chromium --browser webkit
"""
import json
import re

import pytest
from playwright.sync_api import expect

from conftest import (GLASNOST, P1, FakeServer, answer_item, connect, finish_selfcheck, read_store, seed, seed_gate, setup_profile,
                      sign_in, submit_answer)

WEAK_PARAGRAPH = (
    "Gorbachev became the leader of the Soviet Union in 1985. In 1986 there was the disaster at Chernobyl. "
    "In 1988 there was a party conference in Moscow. Then in 1989 there were elections to a new Congress. "
    "Yeltsin's reforms in 1993 also showed that the party had lost control. The party collapsed in the end."
)

STRONG_PARAGRAPH = (
    "Openness under glasnost did most to destroy the authority of the Communist Party, because it ended the party's "
    "control over what people heard. Earlier steps, such as the release of Sakharov in December 1986 and the "
    "publication of Life and Fate in 1987, had already shown that the limits on discussion were moving. In May 1989 "
    "the Congress of People's Deputies was shown on live television for two weeks, which meant that attacks on the "
    "KGB and on Gorbachev reached millions of viewers. As a result the party could no longer claim that criticism "
    "came only from a few dissidents. However, democratisation also mattered, because without the contested "
    "elections of March 1989 there would have been no Congress to broadcast. Overall, glasnost was largely "
    "responsible for the loss of party authority, although it worked together with democratisation and could not "
    "have done so much on its own."
)


def open_app(page, site_url, level="HL"):
    setup_profile(page, site_url, level=level)


def wait_main(page, selector):
    page.wait_for_selector(selector)


# ---------------------------------------------------------------- offline
def test_offline_after_one_visit(page, context, site_url, content):
    open_app(page, site_url)
    page.evaluate("navigator.serviceWorker.ready.then(() => true)")
    page.reload()
    page.wait_for_function("() => !!navigator.serviceWorker.controller")
    context.set_offline(True)
    page.reload()
    wait_main(page, "[data-section]")
    expect(page.locator(f'[data-section="{GLASNOST}"]')).to_be_visible()
    page.goto(site_url + f"#/s/{GLASNOST}")
    expect(page.locator("h1")).to_contain_text("glasnost")
    # A chunk with an archival photograph renders, and the image loads from the cache.
    seed(page, "reading", [[GLASNOST, {"chunksRead": [], "prediction": "Partly.", "revisit": ""}]])
    page.goto(site_url + f"#/s/{GLASNOST}/read/3")
    img = page.locator("figure img").first
    img.wait_for()
    page.wait_for_function("(el) => el.complete && el.naturalWidth > 0", arg=img.element_handle())
    expect(page.locator("figure figcaption").first).to_contain_text("CC BY-SA")
    # A fresh tab in the same context, opened while offline, also starts the app (cold start).
    p2 = context.new_page()
    p2.goto(site_url + f"#/s/{P1}")
    expect(p2.locator("h1")).to_contain_text("German and Italian expansion")
    p2.goto(site_url + "#/timed")
    expect(p2.locator("text=Timed full papers")).to_be_visible()
    p2.goto(site_url + "#/review")
    expect(p2.locator("text=Daily review")).to_be_visible()
    p2.goto(site_url + "#/teacher")
    expect(p2.locator("h1")).to_contain_text("Teacher mode")
    p2.close()


# ---------------------------------------------------------------- gating
def test_practice_gate_requires_reading_and_80_percent(page, site_url, content):
    sec = content[GLASNOST]
    open_app(page, site_url)
    page.goto(site_url + f"#/s/{GLASNOST}")
    expect(page.locator("[data-locked]")).to_be_visible()
    page.goto(site_url + f"#/s/{GLASNOST}/read/0")
    page.fill("#prediction", "Partly: it exposed weaknesses that already existed.")
    page.click("#save-prediction")
    wait_main(page, "svg.diagram")
    for k, chunk in enumerate(sec["context"]["chunks"]):
        page.goto(site_url + f"#/s/{GLASNOST}/read/{k + 2}")
        page.click("#start-checkpoint")
        expect(page.locator("article.chunk")).to_be_hidden()  # text hidden during retrieval
        for it in chunk["checkpoint"]:
            answer_item(page, it, correct=(k != 0))  # chunk 1 answered wrongly
    page.goto(site_url + f"#/s/{GLASNOST}")
    expect(page.locator("[data-locked]")).to_be_visible()
    expect(page.locator("[data-checkpoint]")).to_have_text("75%")
    # Retake checkpoint 1 correctly: best attempt counts, and the gate opens.
    page.goto(site_url + f"#/s/{GLASNOST}/items/checkpoint-K1")
    for it in sec["context"]["chunks"][0]["checkpoint"]:
        answer_item(page, it, correct=True)
    page.goto(site_url + f"#/s/{GLASNOST}")
    expect(page.locator("[data-locked]")).to_have_count(0)
    expect(page.locator("[data-checkpoint]")).to_have_text("100%")
    expect(page.locator("#practice a", has_text="Retrieval")).to_be_visible()


def test_continue_reading_resumes_at_the_first_unread_chunk(page, site_url):
    """"Continue reading" must not send a student back to the start every time (regression)."""
    open_app(page, site_url)
    seed(page, "reading", [[GLASNOST, {"chunksRead": ["K1", "K2"], "prediction": "Partly.", "revisit": ""}]])
    page.goto(site_url + f"#/s/{GLASNOST}")
    link = page.get_by_role("link", name="Continue reading")
    expect(link).to_have_attribute("href", f"#/s/{GLASNOST}/read/4")
    link.click()
    expect(page.locator("article.chunk p.small").first).to_contain_text("Chunk 3 of 4")
    # Once every chunk is read, "Continue reading" goes straight to the wrap-up, not chunk 1 again.
    seed(page, "reading", [[GLASNOST, {"chunksRead": ["K1", "K2", "K3", "K4"], "prediction": "Partly.", "revisit": ""}]])
    page.goto(site_url + f"#/s/{GLASNOST}")
    expect(page.get_by_role("link", name="Continue reading")).to_have_attribute("href", f"#/s/{GLASNOST}/read/6")


# ---------------------------------------------------------------- retry and redraft
def test_feedback_redraft_and_model_reveal(page, site_url, content):
    sec = content[GLASNOST]
    q = sec["essayQuestions"][0]
    open_app(page, site_url)
    seed_gate(page, sec)
    page.goto(site_url + f"#/s/{GLASNOST}/task/{q['questionId']}/paragraph")
    page.wait_for_selector("#answer")
    model_first = q["modelParagraph"]["segments"][0]["text"]
    assert model_first not in page.content(), "model must not be visible before submission"
    submit_answer(page, WEAK_PARAGRAPH)
    finish_selfcheck(page, tap_first=False)
    expect(page.locator("[data-status]")).to_contain_text("Checklist score, not an IB mark.")
    points = page.locator(".point")
    assert 2 <= points.count() <= 3
    expect(points.first.locator("q")).to_be_visible()
    expect(page.locator("[data-redraft-instruction]")).to_be_visible()
    assert "1993" in page.locator("main").inner_text(), "the out-of-timeframe year should be quoted"
    # Model is available after submission.
    page.click("#see-model")
    expect(page.locator("main")).to_contain_text(model_first)
    expect(page.locator("main")).to_contain_text("Plain-language paraphrase of the IB markbands")
    page.go_back()
    page.click("#redraft")
    page.wait_for_selector("#answer")
    expect(page.locator(".draft-old")).to_contain_text("Yeltsin")
    expect(page.locator(".draft-old mark.flag").first).to_be_visible()
    assert page.input_value("#answer").startswith("Gorbachev became the leader")
    submit_answer(page, STRONG_PARAGRAPH)
    finish_selfcheck(page, tap_first=True)
    fixed = page.locator("[data-fixed]")
    expect(fixed).to_contain_text("You fixed:")
    expect(fixed).to_contain_text("timeframe")
    expect(fixed).to_contain_text("judgement")
    attempts = read_store(page, "attempts")
    assert sorted(a["draft"] for a in attempts) == [1, 2]
    d2 = next(a for a in attempts if a["draft"] == 2)
    assert d2["parentSubmissionId"] == next(a for a in attempts if a["draft"] == 1)["submissionId"]
    assert d2["counted"] is True


def test_copy_guard_blocks_copied_redraft(page, site_url, content):
    sec = content[GLASNOST]
    q = sec["essayQuestions"][0]
    open_app(page, site_url)
    seed_gate(page, sec)
    page.goto(site_url + f"#/s/{GLASNOST}/task/{q['questionId']}/paragraph")
    page.wait_for_selector("#answer")
    submit_answer(page, WEAK_PARAGRAPH)
    finish_selfcheck(page)
    page.click("#redraft")
    page.wait_for_selector("#answer")
    copied = " ".join(s["text"] for s in q["modelParagraph"]["segments"])
    submit_answer(page, copied)
    finish_selfcheck(page)
    expect(page.locator("[data-copyguard]")).to_contain_text("Use your own words")
    page.goto(site_url + f"#/s/{GLASNOST}")
    expect(page.locator('[data-task="paragraph"]')).to_contain_text("redraft needed")


# ---------------------------------------------------------------- completion
def do_task_with_redraft(page, site_url, sid, qid, mode, text1, text2):
    page.goto(site_url + f"#/s/{sid}/task/{qid}/{mode}")
    page.wait_for_selector("#answer")
    submit_answer(page, text1)
    finish_selfcheck(page)
    page.click("#redraft")
    page.wait_for_selector("#answer")
    submit_answer(page, text2)
    finish_selfcheck(page)


def test_section_completion_rule(page, site_url, content):
    sec = content[GLASNOST]
    q = sec["essayQuestions"][1]
    open_app(page, site_url)
    seed_gate(page, sec, drills=True)
    page.goto(site_url + f"#/s/{GLASNOST}")
    expect(page.locator('[data-task="plan"]')).to_contain_text("Not yet")
    for mode in ("plan", "paragraph"):
        do_task_with_redraft(page, site_url, GLASNOST, q["questionId"], mode, WEAK_PARAGRAPH, STRONG_PARAGRAPH)
    page.goto(site_url + f"#/s/{GLASNOST}")
    expect(page.locator('[data-task="plan"]')).to_contain_text("Done")
    expect(page.locator('[data-task="essay"]')).to_contain_text("Not yet")
    page.goto(site_url)
    expect(page.locator(f'[data-section="{GLASNOST}"] .badge.done')).to_have_count(0)
    do_task_with_redraft(page, site_url, GLASNOST, q["questionId"], "essay", WEAK_PARAGRAPH, STRONG_PARAGRAPH + "\n\n" + STRONG_PARAGRAPH.replace("Openness", "Glasnost, or openness,"))
    page.goto(site_url)
    expect(page.locator(f'[data-section="{GLASNOST}"] .badge.done')).to_be_visible()
    expect(page.locator('[data-paper-progress="P3"]')).to_contain_text("1 of 22 sections complete")


def test_paper1_completion_needs_all_four_questions(page, site_url, content):
    sec = content[P1]
    s = sec["sourceSets"][0]
    open_app(page, site_url)
    seed_gate(page, sec, drills=True)
    text = ("Source A says the Nazis wanted to expand German territory. It also says they wanted the German race to be "
            "the most powerful nation. It says they wanted peace only to rearm.")
    for qq in s["questions"][:4]:  # Q1(a), Q1(b), Q2, Q3
        do_task_with_redraft(page, site_url, P1, qq["questionId"], qq["part"], text, text + " This is a further point.")
    page.goto(site_url + f"#/s/{P1}")
    expect(page.locator('[data-task="p1q1"]')).to_contain_text("Done")
    expect(page.locator('[data-task="p1q4"]')).to_contain_text("Not yet")
    page.goto(site_url)
    expect(page.locator(f'[data-section="{P1}"] .badge.done')).to_have_count(0)
    q4 = s["questions"][4]
    do_task_with_redraft(page, site_url, P1, q4["questionId"], q4["part"], text, text + " Source C and the Rhineland in 1936 support this.")
    page.goto(site_url)
    expect(page.locator(f'[data-section="{P1}"] .badge.done')).to_be_visible()


def test_sl_hides_paper3(page, site_url):
    open_app(page, site_url, level="SL")
    expect(page.locator('[data-paper="P3"]')).to_have_count(0)
    expect(page.locator('[data-paper="P1"]')).to_be_visible()
    expect(page.locator('[data-paper="P2"]')).to_be_visible()


def test_no_taught_status_badge_anywhere(page, site_url):
    """The app is standalone: no section is ever flagged by classroom teaching pace."""
    open_app(page, site_url)
    expect(page.locator('[data-section="P2-12-SINO"] .badge.coming')).to_have_count(0)
    expect(page.locator(".badge.coming")).to_have_count(0)


# ---------------------------------------------------------------- sync, sign-in, inbox, restore
def synced_page(browser, server):
    ctx = browser.new_context(service_workers="block", viewport={"width": 1024, "height": 1180})
    connect(ctx, server)
    return ctx, ctx.new_page()


def test_sign_in_rules(browser, site_url):
    server = FakeServer()
    ctx, page = synced_page(browser, server)
    page.goto(site_url)
    page.wait_for_selector("#sign-in")  # with sync on, a new device must sign in
    sign_in(page, site_url, code="11B", expect_dashboard=False)
    expect(page.locator("#signin-error")).to_have_text("That class code is not right.")
    sign_in(page, site_url, pin="0000", expect_dashboard=False)
    expect(page.locator("#signin-error")).to_contain_text("do not match")
    ctx.set_offline(True)  # stay on the sign-in screen that is already open
    page.fill("#class-code", "12A")
    page.fill("#student-id", "S99")
    page.fill("#pin", "4821")
    page.click("#sign-in")
    expect(page.locator("#signin-error")).to_contain_text("first sign-in needs the internet")
    ctx.set_offline(False)
    sign_in(page, site_url)
    profile = read_store(page, "profile")[0]
    assert profile["studentId"] == "S99" and profile["token"] == "S99.1.signed" and "pin" not in profile, "the PIN is not stored"
    # After the first sign-in the app opens offline (the service worker is tested separately).
    expect(page.locator("#sync-status")).to_have_text("All work sent")
    ctx.close()


def test_sync_queue_offline_then_retry(browser, site_url, content):
    server = FakeServer(fail_submits=1)
    ctx, page = synced_page(browser, server)
    sec = content[GLASNOST]
    q = sec["essayQuestions"][0]
    sign_in(page, site_url)
    seed_gate(page, sec)
    page.goto(site_url + f"#/s/{GLASNOST}/task/{q['questionId']}/plan")
    page.wait_for_selector("#answer")
    ctx.set_offline(True)
    submit_answer(page, WEAK_PARAGRAPH)
    finish_selfcheck(page)
    expect(page.locator("#sync-status")).to_have_text("Offline · 1 answer waiting to send")
    assert not [c for c in server.calls if c["action"] == "submit"]
    ctx.set_offline(False)
    expect(page.locator("#sync-status")).to_have_text("1 answer waiting to send", timeout=10000)
    q_items = [x for x in read_store(page, "syncQueue") if x["kind"] == "submit"]
    assert len(q_items) == 1 and q_items[0]["tries"] == 1
    assert q_items[0]["nextAt"] > page.evaluate("Date.now()"), "a failed send waits for its backoff delay"
    page.evaluate("window.dispatchEvent(new Event('online'))")
    expect(page.locator("#sync-status")).to_have_text("All work sent", timeout=10000)
    sent = [c for c in server.calls if c["action"] == "submit"]
    assert len(sent) == 2 and len(server.submissions) == 1
    body = sent[1]
    assert body["studentId"] == "S99" and body["token"] == "S99.1.signed" and "pin" not in body
    payload = body["payload"]
    assert payload["schema"] == "dp27.submission.v1" and payload["taskType"] == "plan" and payload["draft"] == 1
    assert set(payload) == {"schema", "submissionId", "parentSubmissionId", "studentId", "level", "sectionId", "questionId", "paper",
                            "taskType", "draft", "questionText", "commandTerm", "namedFactor", "timeframe", "sourceSetId",
                            "responseText", "responses", "wordCount", "minutesSpent", "timed", "autoCheck", "selfCheck",
                            "createdAt", "appVersion"}, "exactly the contract fields"
    ctx.close()


def test_progress_snapshot_carries_a_backup(browser, site_url, content):
    server = FakeServer()
    ctx, page = synced_page(browser, server)
    sec = content[GLASNOST]
    q = sec["essayQuestions"][0]
    sign_in(page, site_url)
    seed_gate(page, sec)
    page.goto(site_url + f"#/s/{GLASNOST}/task/{q['questionId']}/plan")
    page.wait_for_selector("#answer")
    submit_answer(page, WEAK_PARAGRAPH)
    finish_selfcheck(page)
    page.wait_for_function("() => true")
    for _ in range(60):
        if server.progress:
            break
        page.wait_for_timeout(100)
    assert server.progress, "a progress snapshot is sent after work is saved"
    snap = server.progress[-1]
    assert snap["schema"] == "dp27.progress.v1" and snap["studentId"] == "S99"
    row = next(x for x in snap["sections"] if x["sectionId"] == GLASNOST)
    assert row["checkpoint"] == 1 and row["tasksTotal"] == 3
    stores = snap["backup"]["stores"]
    assert len(stores["attempts"]) == 1 and "profile" not in stores and "syncQueue" not in stores, "no token in the backup"
    ctx.close()


def test_teacher_feedback_inbox_and_redraft(browser, site_url, content):
    server = FakeServer()
    ctx, page = synced_page(browser, server)
    sec = content[GLASNOST]
    q = sec["essayQuestions"][0]
    sign_in(page, site_url)
    seed_gate(page, sec)
    page.goto(site_url + f"#/s/{GLASNOST}/task/{q['questionId']}/paragraph")
    page.wait_for_selector("#answer")
    submit_answer(page, WEAK_PARAGRAPH)
    finish_selfcheck(page)
    for _ in range(60):
        if server.submissions:
            break
        page.wait_for_timeout(100)
    sub_id = next(iter(server.submissions))
    # The feedback system writes feedback; the endpoint releases it (without the teacher-only mark).
    server.feedback.append({"schema": "dp27.feedback.v1", "submissionId": sub_id, "studentId": "S99",
        "placement": {"type": "band", "value": "7–9 quality", "outOf": 15},
        "points": [{"quote": "The party collapsed in the end.", "missing": "a judgement that weighs glasnost", "action": "End with a sentence that says how far glasnost was responsible."}],
        "redraftInstruction": "Rewrite your last sentence so it weighs glasnost against democratisation.",
        "improved": None, "forwardTarget": "Name the factor in every topic sentence.", "writtenAt": "2026-11-06T15:00:00Z"})
    page.goto(site_url + "#/inbox")
    item = page.locator(f'[data-inbox-item="{sub_id}"]')
    expect(item).to_contain_text("7–9 quality")
    expect(page.locator("#inbox-count")).to_have_text("1")
    item.locator("a.btn").click()
    card = page.locator(f'[data-teacher-feedback="{sub_id}"]')
    expect(card).to_contain_text("Rewrite your last sentence so it weighs glasnost")
    expect(card).to_contain_text("The party collapsed in the end.")
    expect(page.locator("#inbox-count")).to_be_hidden()
    assert "markForPrediction" not in json.dumps(read_store(page, "feedback"))
    expect(page.locator("#redraft")).to_have_text("Redraft after teacher feedback")
    page.click("#redraft")
    page.wait_for_selector("#answer")
    submit_answer(page, STRONG_PARAGRAPH)
    finish_selfcheck(page)
    d2 = next(a for a in read_store(page, "attempts") if a["draft"] == 2)
    assert d2["afterTeacherFeedback"] is True and d2["counted"] is True
    page.goto(site_url + f"#/s/{GLASNOST}")
    expect(page.locator('[data-task="paragraph"]')).to_contain_text("Done")
    ctx.close()


def write_paragraph(page, site_url, content):
    sec = content[GLASNOST]
    q = sec["essayQuestions"][0]
    seed_gate(page, sec)
    page.goto(site_url + f"#/s/{GLASNOST}/task/{q['questionId']}/paragraph")
    page.wait_for_selector("#answer")
    submit_answer(page, WEAK_PARAGRAPH)
    finish_selfcheck(page)


def test_instant_feedback_button(browser, site_url, content):
    server = FakeServer()
    ctx, page = synced_page(browser, server)
    sign_in(page, site_url)
    write_paragraph(page, site_url, content)
    page.click("#instant-feedback")
    card = page.locator("[data-teacher-feedback]")
    expect(card).to_contain_text("Instant feedback")
    expect(card).to_contain_text("Written automatically")
    expect(card).to_contain_text("Rewrite your last sentence as a judgement on glasnost.")
    expect(page.locator("[data-instant]")).to_have_count(0)
    call = next(c for c in server.calls if c.get("action") == "instantFeedback")
    assert call["payload"]["studentId"] == "S99" and call["payload"]["responseText"] == WEAK_PARAGRAPH
    stored = read_store(page, "feedback")
    assert len(stored) == 1 and "markForPrediction" not in json.dumps(stored)
    expect(page.locator("#inbox-count")).to_be_hidden()  # opened on screen, so not unread
    page.reload()
    expect(page.locator("[data-teacher-feedback]")).to_contain_text("Instant feedback")
    expect(page.locator("#redraft")).to_have_text("Redraft after teacher feedback")
    ctx.close()


def test_instant_feedback_explains_failures(browser, site_url, content):
    server = FakeServer(instant_error="feedback_limit")
    ctx, page = synced_page(browser, server)
    sign_in(page, site_url)
    write_paragraph(page, site_url, content)
    page.click("#instant-feedback")
    expect(page.locator("#instant-status")).to_contain_text("a lot of feedback in the last hour")
    expect(page.locator("#instant-feedback")).to_be_enabled()
    assert read_store(page, "feedback") == []
    ctx.close()


CONTRAST = """(el) => {
  const rgb = (s) => (s.match(/[\\d.]+/g) || []).map(Number);
  const lum = ([r, g, b]) => [r, g, b].map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : ((v + 0.055) / 1.055) ** 2.4; })
    .reduce((a, v, i) => a + v * [0.2126, 0.7152, 0.0722][i], 0);
  let bg = el, c;
  while (bg) { c = rgb(getComputedStyle(bg).backgroundColor); if (c.length === 3 || c[3] > 0) break; bg = bg.parentElement; }
  const [a, b] = [lum(rgb(getComputedStyle(el).color)), lum(c || [255, 255, 255])];
  return (Math.max(a, b) + 0.05) / (Math.min(a, b) + 0.05);
}"""


def test_dark_mode_buttons_are_readable(browser, site_url, content):
    """Regression: a dark-mode rule once gave every button dark text, hiding outline buttons and tappable sentences."""
    ctx = browser.new_context(color_scheme="dark", service_workers="block")
    page = ctx.new_page()
    open_app(page, site_url)
    sec = content[GLASNOST]
    seed_gate(page, sec)
    page.goto(site_url + f"#/s/{GLASNOST}/task/{sec['essayQuestions'][0]['questionId']}/paragraph")
    page.wait_for_selector("#answer")
    submit_answer(page, WEAK_PARAGRAPH)
    checks = {".sentence-pick": None, "button.link": None}
    for sel in checks:
        checks[sel] = page.locator(sel).first.evaluate(CONTRAST)
    finish_selfcheck(page)
    for sel in ("#redraft", "#see-model"):
        checks[sel] = page.locator(sel).evaluate(CONTRAST)
    low = {k: round(v, 2) for k, v in checks.items() if v < 4.5}
    assert not low, f"text contrast below 4.5:1 in dark mode: {low}"
    ctx.close()


def test_no_instant_feedback_button_without_class_server(page, site_url, content):
    open_app(page, site_url)
    write_paragraph(page, site_url, content)
    expect(page.locator("[data-status]")).to_be_visible()
    expect(page.locator("#instant-feedback")).to_have_count(0)


def test_restore_on_a_new_device(browser, site_url):
    backup = {"schema": "dp27.export.v1", "stores": {
        "attempts": [{"k": "11111111-1111-4111-8111-111111111111", "v": {"submissionId": "11111111-1111-4111-8111-111111111111",
            "sectionId": GLASNOST, "questionId": "P3-16-B4-GLASNOST-Q01", "taskType": "plan", "draft": 1, "createdAt": "2026-11-05T09:00:00Z",
            "responseText": "Saved on the old iPad.", "questionText": "q", "wordCount": 4, "local": {"stage": "done", "checks": [], "points": [], "scored": {"met": 0, "total": 7, "results": []}}}}],
        "reading": [{"k": GLASNOST, "v": {"chunksRead": ["K1", "K2"], "prediction": "Partly.", "revisit": ""}}]}}
    server = FakeServer(backup=backup)
    ctx, page = synced_page(browser, server)
    sign_in(page, site_url, expect_dashboard=False)
    page.wait_for_selector("#restore-yes")
    page.click("#restore-yes")
    page.wait_for_selector("[data-section]")
    attempts = read_store(page, "attempts")
    assert [a["responseText"] for a in attempts] == ["Saved on the old iPad."]
    expect(page.locator(f'[data-section="{GLASNOST}"]')).to_contain_text("2/4")
    ctx.close()


# ---------------------------------------------------------------- export and restore
def test_export_and_restore(browser, page, site_url, content, tmp_path):
    sec = content[GLASNOST]
    q = sec["essayQuestions"][0]
    open_app(page, site_url)
    seed_gate(page, sec)
    page.goto(site_url + f"#/s/{GLASNOST}/task/{q['questionId']}/plan")
    page.wait_for_selector("#answer")
    submit_answer(page, WEAK_PARAGRAPH)
    finish_selfcheck(page)
    page.goto(site_url + "#/settings")
    downloads = []
    page.on("download", lambda d: downloads.append(d))
    page.click("#export-work")
    for _ in range(50):
        if len(downloads) >= 2:
            break
        page.wait_for_timeout(100)
    names = sorted(d.suggested_filename for d in downloads)
    assert len(names) == 2 and {n.rsplit(".", 1)[1] for n in names} == {"json", "html"}, names
    assert all(n.startswith("DP27-") and "S99" in n for n in names), names
    jpath = tmp_path / "work.json"
    next(d for d in downloads if d.suggested_filename.endswith(".json")).save_as(jpath)
    data = json.loads(jpath.read_text())
    assert data["schema"] == "dp27.export.v1" and len(data["stores"]["attempts"]) == 1
    hpath = tmp_path / "report.html"
    next(d for d in downloads if d.suggested_filename.endswith(".html")).save_as(hpath)
    assert "Checklist scores are not IB marks." in hpath.read_text()
    # Restore into a new, empty browser profile.
    ctx2 = browser.new_context()
    p2 = ctx2.new_page()
    setup_profile(p2, site_url)
    p2.goto(site_url + "#/settings")
    p2.set_input_files("#import-file", str(jpath))
    expect(p2.locator("#toast")).to_contain_text("restored")
    assert len(read_store(p2, "attempts")) == 1
    ctx2.close()


# ---------------------------------------------------------------- accessibility and layout
def test_checkpoint_by_keyboard(page, site_url, content):
    it = content[GLASNOST]["context"]["chunks"][0]["checkpoint"][0]
    open_app(page, site_url)
    page.goto(site_url + f"#/s/{GLASNOST}/items/checkpoint-K1")
    correct = next(o for o in it["options"] if o["correct"])
    box = page.locator(f'[data-item="{it["itemId"]}"]')
    box.get_by_label(correct["text"], exact=True).focus()
    page.keyboard.press("Space")
    box.locator("button.check").focus()
    page.keyboard.press("Enter")
    expect(box.locator(".result")).to_contain_text("Correct")


@pytest.mark.parametrize("size", [(390, 844), (768, 1024), (1024, 768), (1280, 800)], ids=["phone", "ipad-portrait", "ipad-landscape", "laptop-13"])
def test_no_horizontal_scroll(page, site_url, content, size):
    page.set_viewport_size({"width": size[0], "height": size[1]})
    open_app(page, site_url)
    seed_gate(page, content[P1])
    for h in ["", f"#/s/{GLASNOST}/read/0", f"#/s/{P1}", f"#/s/{P1}/task/P1-CS2-CAUSES-SS01-Q4/p1q4", f"#/s/{GLASNOST}/recall",
              "#/timed", "#/timed/start/P1-CS1-A", "#/timed/start/P2-A", "#/timed/start/P3-A", "#/review", "#/teacher"]:
        page.goto(site_url + h)
        page.wait_for_timeout(500)
        over = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
        assert over <= 1, f"{h or 'dashboard'} overflows by {over}px at {size}"


@pytest.mark.parametrize("size", [(768, 1024), (1024, 768)], ids=["ipad-portrait", "ipad-landscape"])
def test_timed_writer_no_horizontal_scroll(page, site_url, size):
    """The Paper 1 writer screen (sources block, 5 stacked parts, sticky timer) is the widest and
    most layout-risky view the timed-papers feature adds, so it gets its own iPad check."""
    page.set_viewport_size({"width": size[0], "height": size[1]})
    setup_profile(page, site_url)
    page.goto(site_url + "#/timed/start/P1-CS1-A")
    page.get_by_role("button", name="Start the timer").click()
    page.wait_for_selector("#submit-paper")
    over = page.evaluate("document.documentElement.scrollWidth - document.documentElement.clientWidth")
    assert over <= 1, f"timed writer overflows by {over}px at {size}"


def test_dark_mode(page, site_url):
    page.emulate_media(color_scheme="dark")
    open_app(page, site_url)
    bg = page.evaluate("getComputedStyle(document.body).backgroundColor")
    assert bg == "rgb(21, 23, 27)", bg


def test_practice_log_reaches_the_server_without_answer_text(browser, site_url, content):
    """Checked items and read chunks are logged for the teacher dashboard; the log never carries what was typed."""
    server = FakeServer()
    context = browser.new_context(service_workers="block")
    connect(context, server)
    page = context.new_page()
    sign_in(page, site_url)
    page.goto(site_url + f"#/s/{GLASNOST}/read/0")
    page.fill("#prediction", "Partly: it exposed weaknesses that already existed.")
    page.click("#save-prediction")
    wait_main(page, "svg.diagram")
    page.goto(site_url + f"#/s/{GLASNOST}/read/2")
    page.click("#start-checkpoint")
    page.evaluate("import('./js/progress.js').then(m => m.recordItem('%s-C01', 1, 'typed answer'))" % GLASNOST)
    page.evaluate("import('./js/track.js').then(m => m.flushEvents())")
    page.wait_for_timeout(800)
    kinds = {e["type"] for e in server.events}
    assert {"open", "notes", "item"} <= kinds, kinds
    item = next(e for e in server.events if e["type"] == "item")
    assert item["sectionId"] == GLASNOST and item["score"] == 1 and "response" not in item
    assert "typed answer" not in json.dumps(server.events)
    left = page.evaluate("import('./js/db.js').then(m => m.db.all('syncQueue')).then(q => q.filter(x => x.kind === 'event').length)")
    assert left == 0, "sent events must leave the queue"
    context.close()
