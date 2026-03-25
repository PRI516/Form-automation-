import pymysql
import sys
import os

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import get_config

def main():
    config = get_config()
    db_config = config.db_config
    
    try:
        conn = pymysql.connect(
            host=db_config.host, 
            port=db_config.port, 
            user=db_config.user, 
            password=db_config.password, 
            database=db_config.db,
            charset='utf8mb4', 
            autocommit=True
        )
        with conn.cursor() as cur:
            cur.execute("ALTER TABLE university_selectors MODIFY COLUMN selector_type ENUM('css', 'xpath', 'id', 'name', 'aria', 'text') DEFAULT 'css'")
            print("Successfully updated university_selectors table schema.")
        conn.close()
    except Exception as e:
        print(f"Error: {e}")

if __name__ == "__main__":
    main()
