#!/usr/bin/env bash

# Backend initialization script
# Executed when the Docker container starts

set -e

echo "=========================================="
echo "Iniciando Recalled Backend"
echo "=========================================="

# Wait briefly to ensure mounted directories are available
sleep 2

# Ensure required directories exist
echo "Verificando directorios..."
mkdir -p /app/data /app/uploads/photos /app/logs

# Set correct permissions
chmod -R 755 /app/uploads /app/data /app/logs

# Initialize the database and ensure the admin account exists
RECALLED_SKIP_SQLITE_FK=1 python << END
from app import create_app, db
from app.models.user import User
import os

app = create_app()
with app.app_context():
    # Create all tables (no-op if they already exist)
    db.create_all()

    # Add TOTP columns to existing databases
    import sqlalchemy
    inspector = sqlalchemy.inspect(db.engine)
    columns = [col["name"] for col in inspector.get_columns("users")]
    if "totp_secret" not in columns:
        with db.engine.connect() as conn:
            conn.execute(sqlalchemy.text(
                "ALTER TABLE users ADD COLUMN totp_secret VARCHAR(32)"
            ))
            conn.execute(sqlalchemy.text(
                "ALTER TABLE users ADD COLUMN totp_enabled BOOLEAN NOT NULL DEFAULT 0"
            ))
            conn.commit()
        print("✓ TOTP columns added to users table")
    
    # Add is_private column to reviews table
    review_columns = [col["name"] for col in inspector.get_columns("reviews")]
    if "is_private" not in review_columns:
        with db.engine.connect() as conn:
            conn.execute(sqlalchemy.text(
                "ALTER TABLE reviews ADD COLUMN is_private BOOLEAN NOT NULL DEFAULT 0"
            ))
            conn.commit()
        print("✓ is_private column added to reviews table")
    if "inherits_place_visibility" not in review_columns:
        with db.engine.connect() as conn:
            conn.execute(sqlalchemy.text(
                "ALTER TABLE reviews ADD COLUMN inherits_place_visibility BOOLEAN NOT NULL DEFAULT 0"
            ))
            conn.commit()
        print("✓ inherits_place_visibility column added to reviews table")

    # Drop email column from users table (no longer used)
    user_columns = [col["name"] for col in inspector.get_columns("users")]
    if "email" in user_columns:
        with db.engine.connect() as conn:
            conn.execute(sqlalchemy.text(
                "ALTER TABLE users RENAME TO users_old"
            ))
            conn.execute(sqlalchemy.text(
                "CREATE TABLE users ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "username VARCHAR(50) NOT NULL UNIQUE, "
                "password_hash VARCHAR(255) NOT NULL, "
                "is_admin BOOLEAN DEFAULT 0, "
                "created_at DATETIME, "
                "updated_at DATETIME, "
                "totp_secret VARCHAR(32), "
                "totp_enabled BOOLEAN NOT NULL DEFAULT 0)"
            ))
            conn.execute(sqlalchemy.text(
                "INSERT INTO users (id, username, password_hash, is_admin, created_at, updated_at, totp_secret, totp_enabled) "
                "SELECT id, username, password_hash, is_admin, created_at, updated_at, totp_secret, totp_enabled FROM users_old"
            ))
            conn.execute(sqlalchemy.text(
                "DROP TABLE users_old"
            ))
            conn.execute(sqlalchemy.text(
                "CREATE UNIQUE INDEX ix_users_username ON users (username)"
            ))
            conn.commit()
        print("✓ email column removed from users table")

    # Add is_private and created_by columns to places table
    place_columns = [col["name"] for col in inspector.get_columns("places")]
    if "is_private" not in place_columns:
        with db.engine.connect() as conn:
            conn.execute(sqlalchemy.text(
                "ALTER TABLE places ADD COLUMN is_private BOOLEAN NOT NULL DEFAULT 0"
            ))
            conn.commit()
        print("✓ is_private column added to places table")
    if "created_by" not in place_columns:
        with db.engine.connect() as conn:
            conn.execute(sqlalchemy.text(
                "ALTER TABLE places ADD COLUMN created_by INTEGER REFERENCES users(id) ON DELETE SET NULL"
            ))
            conn.commit()
        print("✓ created_by column added to places table")
    if "content_type" not in place_columns:
        with db.engine.connect() as conn:
            conn.execute(sqlalchemy.text(
                "ALTER TABLE places ADD COLUMN content_type VARCHAR(20) NOT NULL DEFAULT 'place'"
            ))
            conn.execute(sqlalchemy.text(
                "CREATE INDEX IF NOT EXISTS ix_places_content_type ON places (content_type)"
            ))
            conn.commit()
        print("✓ content_type column added to places table")
    else:
        with db.engine.connect() as conn:
            conn.execute(sqlalchemy.text(
                "UPDATE places SET content_type = 'place' WHERE content_type IS NULL OR TRIM(content_type) = ''"
            ))
            conn.execute(sqlalchemy.text(
                "CREATE INDEX IF NOT EXISTS ix_places_content_type ON places (content_type)"
            ))
            conn.commit()

    if "details" not in place_columns:
        with db.engine.connect() as conn:
            conn.execute(sqlalchemy.text(
                "ALTER TABLE places ADD COLUMN details TEXT NOT NULL DEFAULT '{}'"
            ))
            conn.commit()
        print("✓ details column added to places table")
    else:
        with db.engine.connect() as conn:
            conn.execute(sqlalchemy.text(
                "UPDATE places SET details = '{}' WHERE details IS NULL OR TRIM(details) = ''"
            ))
            conn.commit()

    # Add totp_last_counter to users table (replay prevention)
    user_columns = [col["name"] for col in inspector.get_columns("users")]
    if "totp_last_counter" not in user_columns:
        with db.engine.connect() as conn:
            conn.execute(sqlalchemy.text(
                "ALTER TABLE users ADD COLUMN totp_last_counter INTEGER"
            ))
            conn.commit()
        print("✓ totp_last_counter column added to users table")

    # Add recovery_codes to users table (2FA recovery codes)
    user_columns = [col["name"] for col in inspector.get_columns("users")]
    if "recovery_codes" not in user_columns:
        with db.engine.connect() as conn:
            conn.execute(sqlalchemy.text(
                "ALTER TABLE users ADD COLUMN recovery_codes JSON"
            ))
            conn.commit()
        print("✓ recovery_codes column added to users table")

    # Add token_version to users table (logout token revocation)
    user_columns = [col["name"] for col in inspector.get_columns("users")]
    if "token_version" not in user_columns:
        with db.engine.connect() as conn:
            conn.execute(sqlalchemy.text(
                "ALTER TABLE users ADD COLUMN token_version INTEGER NOT NULL DEFAULT 0"
            ))
            conn.commit()
        print("✓ token_version column added to users table")

    # Create sharing tables used by whitelist visibility controls
    with db.engine.connect() as conn:
        conn.execute(sqlalchemy.text(
            "CREATE TABLE IF NOT EXISTS place_visible_users ("
            "place_id INTEGER NOT NULL REFERENCES places(id) ON DELETE CASCADE, "
            "user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, "
            "PRIMARY KEY (place_id, user_id))"
        ))
        conn.execute(sqlalchemy.text(
            "CREATE TABLE IF NOT EXISTS review_visible_users ("
            "review_id INTEGER NOT NULL REFERENCES reviews(id) ON DELETE CASCADE, "
            "user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE, "
            "PRIMARY KEY (review_id, user_id))"
        ))
        conn.execute(sqlalchemy.text(
            "CREATE INDEX IF NOT EXISTS ix_place_visible_users_user_id ON place_visible_users (user_id)"
        ))
        conn.execute(sqlalchemy.text(
            "CREATE INDEX IF NOT EXISTS ix_review_visible_users_user_id ON review_visible_users (user_id)"
        ))
        conn.commit()
    print("✓ sharing visibility tables verified")

    print("✓ Base de datos verificada")

    # Create the administrator user if it does not exist
    admin_username = os.getenv('ADMIN_USERNAME', 'admin')
    admin_password = os.getenv('ADMIN_PASSWORD')
    if not admin_password:
        print('ERROR: ADMIN_PASSWORD environment variable is required')
        exit(1)

    existing_admin = User.query.filter_by(username=admin_username).first()
    if not existing_admin:
        admin = User(
            username=admin_username,
            is_admin=True
        )
        admin.set_password(admin_password)
        db.session.add(admin)
        db.session.commit()
        print(f"✓ Usuario administrador creado: {admin_username}")
        print(f"  IMPORTANTE: Cambiar la contraseña después del primer login")
    else:
        print(f"✓ Usuario administrador ya existe: {admin_username}")
END

echo "=========================================="
echo "Configuración completada"
echo "Iniciando servidor Flask..."
echo "=========================================="

# Start the Flask application with Gunicorn in production
if [ "$FLASK_ENV" = "production" ]; then
    echo "Modo: PRODUCCIÓN"
    exec gunicorn -w 4 -b 0.0.0.0:5000 --timeout 120 --access-logfile /app/logs/access.log --error-logfile /app/logs/error.log "run:app"
else
    echo "Modo: DESARROLLO"
    exec flask run --host=0.0.0.0 --port=5000
fi
