from flask import Blueprint, render_template


research = Blueprint("research", __name__)


@research.route("/research")
def view_research():
    return render_template("research.html")