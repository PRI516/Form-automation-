import pymysql
import sys
import os

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import config

def main():
    try:
        conn = pymysql.connect(
            host=config.MYSQL_HOST,
            port=config.MYSQL_PORT,
            user=config.MYSQL_USER,
            password=config.MYSQL_PASSWORD,
            database=config.MYSQL_DB,
            charset='utf8mb4'
        )
        
        with conn.cursor() as cur:
            cur.execute("ALTER TABLE university_selectors MODIFY COLUMN selector_type ENUM('css', 'xpath', 'id', 'name', 'aria', 'text') DEFAULT 'css'")
            conn.commit()
            print("Successfully updated university_selectors table schema.")
            
        conn.close()
    except Exception as e:
        print(f"Error updating database: {e}")

if __name__ == "__main__":
    main()
