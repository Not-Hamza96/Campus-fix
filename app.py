"""CampusFix - Smart campus issue tracking & reporting.
Run with:  streamlit run app.py
"""
import os
from datetime import datetime

import pandas as pd
import streamlit as st

import db

st.set_page_config(page_title="CampusFix", page_icon="🛠️", layout="wide")
db.init_db()

STATUS_ICON = {"Open": "🔴", "In Progress": "🟠", "Resolved": "🟢", "Closed": "⚪", "Rejected": "⚫"}
PRIORITY_ICON = {"Low": "🟦", "Medium": "🟨", "High": "🟧", "Critical": "🟥"}

# ------------------------------------------------------------------ auth
def auth_page():
    st.title("🛠️ CampusFix")
    st.caption("Report campus problems. Track them until they're fixed.")
    login_tab, signup_tab = st.tabs(["Login", "Sign up (students)"])

    with login_tab:
        with st.form("login"):
            email = st.text_input("Email")
            password = st.text_input("Password", type="password")
            if st.form_submit_button("Login", type="primary"):
                user = db.authenticate(email, password)
                if user:
                    st.session_state.user = user
                    st.rerun()
                st.error("Invalid email or password.")
        st.info("Demo admin → **admin@campus.edu** / **admin123** (change this after first login in production).")

    with signup_tab:
        with st.form("signup"):
            name = st.text_input("Full name")
            email = st.text_input("College email")
            pw = st.text_input("Password (min 6 characters)", type="password")
            if st.form_submit_button("Create account"):
                if not name.strip() or "@" not in email or len(pw) < 6:
                    st.error("Please enter a name, valid email and a password of 6+ characters.")
                elif db.create_user(name, email, pw):
                    st.success("Account created! Switch to the Login tab.")
                else:
                    st.error("That email is already registered.")


# ------------------------------------------------------------------ shared widgets
def issues_dataframe(issues):
    rows = []
    for i in issues:
        rows.append({
            "ID": i["id"],
            "Title": i["title"],
            "Category": i["category"],
            "Location": i["location"],
            "Priority": f"{PRIORITY_ICON[i['priority']]} {i['priority']}",
            "Status": f"{STATUS_ICON[i['status']]} {i['status']}",
            "Assigned to": i["assigned_to"] or "—",
            "Reported by": i.get("reporter", ""),
            "Created": i["created_at"],
            "SLA": "⏰ Overdue" if db.is_overdue(i) else "",
        })
    return pd.DataFrame(rows)


def show_issue_detail(issue_id, user, allow_comment=True):
    issue = db.get_issue(issue_id)
    if not issue:
        st.warning("Issue not found.")
        return
    st.subheader(f"#{issue['id']} · {issue['title']}")
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Status", f"{STATUS_ICON[issue['status']]} {issue['status']}")
    c2.metric("Priority", f"{PRIORITY_ICON[issue['priority']]} {issue['priority']}")
    c3.metric("Category", issue["category"])
    c4.metric("Location", issue["location"])
    st.write(issue["description"])
    st.caption(f"Reported by {issue['reporter']} on {issue['created_at']} · "
               f"Assigned to: {issue['assigned_to'] or 'not yet assigned'}")
    if db.is_overdue(issue):
        st.error("This issue has passed its target resolution time for its priority.")
    if issue["image_path"] and os.path.exists(issue["image_path"]):
        st.image(issue["image_path"], width=350)

    st.markdown("**Timeline**")
    for u in db.get_updates(issue_id):
        who = f"{u['author']} (admin)" if u["role"] == "admin" else u["author"]
        st.markdown(f"- `{u['created_at']}` **{who}**: {u['message']}")

    if allow_comment:
        with st.form(f"comment_{issue_id}", clear_on_submit=True):
            msg = st.text_input("Add a comment")
            if st.form_submit_button("Post comment") and msg.strip():
                db.add_comment(issue_id, user["id"], msg)
                st.rerun()


# ------------------------------------------------------------------ student pages
def report_page(user):
    st.header("📝 Report an issue")
    col_form, col_hint = st.columns([2, 1])
    with col_form:
        title = st.text_input("Issue title", placeholder="e.g. Ceiling fan not working")
        category = st.selectbox("Category", db.CATEGORIES)
        location = st.text_input("Location", placeholder="e.g. Block B, Room 204")
        description = st.text_area("Describe the problem", height=140)

        suggested = db.suggest_priority(title, description)
        priority = st.selectbox("Priority", db.PRIORITIES, index=db.PRIORITIES.index(suggested),
                                help="Pre-selected using keywords in your report. You can change it.")
        photo = st.file_uploader("Photo (optional)", type=["png", "jpg", "jpeg"])

        if st.button("Submit report", type="primary"):
            if not (title.strip() and location.strip() and description.strip()):
                st.error("Title, location and description are required.")
            else:
                path = db.save_upload(photo) if photo else None
                new_id = db.create_issue(user["id"], title, category, location, description, priority, path)
                st.success(f"Issue #{new_id} submitted. You can track it under 'My Issues'.")
                st.balloons()

    with col_hint:
        st.markdown("#### 🤖 Smart checks")
        st.write(f"Suggested priority: **{PRIORITY_ICON[suggested]} {suggested}**")
        if title.strip() and location.strip():
            similar = db.find_similar(category, location, title)
            if similar:
                st.warning("Possible duplicates already reported:")
                for s in similar:
                    st.write(f"- #{s['id']} {s['title']} ({s['location']}) — {s['status']}")
            else:
                st.success("No similar open issues found.")


def my_issues_page(user):
    st.header("📋 My issues")
    issues = db.get_issues(user_id=user["id"])
    if not issues:
        st.info("You haven't reported anything yet.")
        return
    st.dataframe(issues_dataframe(issues), hide_index=True, use_container_width=True)
    choice = st.selectbox("View details", [i["id"] for i in issues],
                          format_func=lambda x: next(f"#{i['id']} · {i['title']}" for i in issues if i["id"] == x))
    show_issue_detail(choice, user)


def community_page(user):
    st.header("🌐 Campus-wide issues")
    st.caption("See what's already been reported before filing a new one.")
    search = st.text_input("Search")
    issues = db.get_issues(search=search or None)
    if issues:
        st.dataframe(issues_dataframe(issues), hide_index=True, use_container_width=True)
    else:
        st.info("Nothing found.")


# ------------------------------------------------------------------ admin pages
def dashboard_page():
    st.header("📊 Admin dashboard")
    issues = db.get_issues()
    if not issues:
        st.info("No issues reported yet.")
        return
    df = pd.DataFrame(issues)
    df["overdue"] = [db.is_overdue(i) for i in issues]

    active = df[df["status"].isin(db.ACTIVE_STATUSES)]
    done = df[df["resolved_at"].notna()]
    avg_hours = None
    if not done.empty:
        hrs = (pd.to_datetime(done["resolved_at"]) - pd.to_datetime(done["created_at"])).dt.total_seconds() / 3600
        avg_hours = hrs.mean()

    m = st.columns(5)
    m[0].metric("Total issues", len(df))
    m[1].metric("Open", int((df["status"] == "Open").sum()))
    m[2].metric("In progress", int((df["status"] == "In Progress").sum()))
    m[3].metric("Overdue (SLA)", int(df["overdue"].sum()))
    m[4].metric("Avg. resolution", f"{avg_hours:.1f} h" if avg_hours is not None else "—")

    c1, c2 = st.columns(2)
    with c1:
        st.subheader("By status")
        st.bar_chart(df["status"].value_counts())
    with c2:
        st.subheader("By category")
        st.bar_chart(df["category"].value_counts())

    c3, c4 = st.columns(2)
    with c3:
        st.subheader("Active issues by priority")
        if not active.empty:
            st.bar_chart(active["priority"].value_counts())
        else:
            st.write("No active issues 🎉")
    with c4:
        st.subheader("Hotspot locations")
        st.bar_chart(df["location"].str.title().value_counts().head(8))

    st.subheader("Reports per day")
    per_day = pd.to_datetime(df["created_at"]).dt.date.value_counts().sort_index()
    st.line_chart(per_day)

    overdue = df[df["overdue"]]
    if not overdue.empty:
        st.subheader("⏰ Overdue issues")
        st.dataframe(overdue[["id", "title", "location", "priority", "status", "created_at"]],
                     hide_index=True, use_container_width=True)


def manage_page(admin):
    st.header("🗂️ Manage issues")
    with st.expander("Filters", expanded=True):
        f1, f2, f3 = st.columns(3)
        statuses = f1.multiselect("Status", db.STATUSES, default=db.ACTIVE_STATUSES)
        categories = f2.multiselect("Category", db.CATEGORIES)
        priorities = f3.multiselect("Priority", db.PRIORITIES)
        search = st.text_input("Search title / description / location")
    issues = db.get_issues(statuses=statuses, categories=categories, priorities=priorities,
                           search=search or None)
    st.write(f"**{len(issues)}** issue(s)")
    if not issues:
        return
    table = issues_dataframe(issues)
    st.dataframe(table, hide_index=True, use_container_width=True)
    st.download_button("⬇️ Export CSV", table.to_csv(index=False).encode(),
                       f"campusfix_{datetime.now():%Y%m%d}.csv", "text/csv")

    st.divider()
    chosen = st.selectbox("Select an issue to manage", [i["id"] for i in issues],
                          format_func=lambda x: next(f"#{i['id']} · {i['title']}" for i in issues if i["id"] == x))
    issue = db.get_issue(chosen)
    show_issue_detail(chosen, admin, allow_comment=False)

    st.markdown("#### Update issue")
    with st.form(f"update_{chosen}"):
        a, b, c = st.columns(3)
        status = a.selectbox("Status", db.STATUSES, index=db.STATUSES.index(issue["status"]))
        priority = b.selectbox("Priority", db.PRIORITIES, index=db.PRIORITIES.index(issue["priority"]))
        assigned = c.text_input("Assigned to (staff / team)", value=issue["assigned_to"] or "")
        note = st.text_area("Note for the student (optional)")
        if st.form_submit_button("Save changes", type="primary"):
            db.update_issue(chosen, admin["id"], status, priority, assigned, note)
            st.success("Updated.")
            st.rerun()

    with st.expander("Danger zone"):
        if st.checkbox(f"I want to permanently delete issue #{chosen}"):
            if st.button("Delete issue"):
                db.delete_issue(chosen)
                st.rerun()


# ------------------------------------------------------------------ router
def main():
    user = st.session_state.get("user")
    if not user:
        auth_page()
        return

    st.sidebar.title("🛠️ CampusFix")
    st.sidebar.write(f"👤 **{user['name']}**  \n`{user['role']}`")
    if user["role"] == "admin":
        pages = {"📊 Dashboard": dashboard_page, "🗂️ Manage Issues": lambda: manage_page(user)}
    else:
        pages = {"📝 Report Issue": lambda: report_page(user),
                 "📋 My Issues": lambda: my_issues_page(user),
                 "🌐 Campus Issues": lambda: community_page(user)}
    choice = st.sidebar.radio("Navigate", list(pages))
    if st.sidebar.button("Logout"):
        st.session_state.clear()
        st.rerun()
    pages[choice]()


main()
