from flask import Flask, request, jsonify
from flask_sqlalchemy import SQLAlchemy
from datetime import datetime

app = Flask(__name__)
app.config["SQLALCHEMY_DATABASE_URI"] = "sqlite:///notes.db"
app.config["SQLALCHEMY_TRACK_MODIFICATIONS"] = False
db = SQLAlchemy(app)

class Note(db.Model):
    id = db.Column(db.Integer, primary_key=True)
    text = db.Column(db.Text, nullable=False)
    tag = db.Column(db.String(100), nullable=True)
    created_at = db.Column(db.DateTime, default=datetime.utcnow)

@app.route("/health", methods=["GET"])
def health():
    return jsonify({"status": "ok"}), 200

@app.route("/notes", methods=["GET"])
def get_notes():
    notes = Note.query.order_by(Note.created_at.asc()).all()
    return jsonify([
        {"id": n.id, "text": n.text, "tag": n.tag, "created_at": n.created_at.isoformat()}
        for n in notes
    ])

@app.route("/notes", methods=["POST"])
def add_note():
    data = request.get_json()
    text = data.get("text")
    tag = data.get("tag")
    if not text:
        return jsonify({"error": "Text is required"}), 400
    note = Note(text=text, tag=tag)
    db.session.add(note)
    db.session.commit()
    return jsonify({"id": note.id, "text": note.text, "tag": note.tag, "created_at": note.created_at.isoformat()}), 201

@app.route("/notes/<int:note_id>", methods=["DELETE"])
def delete_note(note_id):
    note = Note.query.get(note_id)
    if not note:
        return jsonify({"error": "Note not found"}), 404
    db.session.delete(note)
    db.session.commit()
    return jsonify({"message": "Note deleted"}), 200

if __name__ == "__main__":
    with app.app_context():
        db.create_all()
    app.run(host="0.0.0.0", port=5000)