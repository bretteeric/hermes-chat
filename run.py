"""開發啟動：python run.py（正式環境請用 gunicorn run:app）"""

import logging

from app import create_app

app = create_app()


if __name__ == "__main__":
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s %(message)s",
    )
    cfg = app.config
    print(
        f"[hermes-chat] 本地 http://127.0.0.1:{cfg['PORT']}  |  "
        f"上游 {cfg['HERMES_URL']}  |  模型 {cfg['HERMES_MODEL']}  |  DB {cfg['DB_PATH']}",
        flush=True,
    )
    app.run(host="0.0.0.0", port=cfg["PORT"], debug=False, threaded=True)
