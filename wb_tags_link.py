import os
import sys
import requests
import time
from functools import partial
import pandas as pd
from pathlib import Path
from datetime import datetime
from typing import Dict, Any, Optional
import atexit
import tempfile
import json

import tkinter as tk
from tkinter import ttk
from tkinter import messagebox, filedialog
import ttkbootstrap as ttk
from ttkbootstrap.constants import *

from concurrent.futures import ThreadPoolExecutor

import psycopg2
from logger_setup import setup_logger
from bitrix_bot import BitrixBot

SCRIPT_NAME = "wb_tags_link_gui"

current_time = datetime.now().strftime("%Y-%m-%d_%H-%M-%S")

LOG_DIRECTORY = f"M:/Pricing/ВБ/Логи скриптов/{SCRIPT_NAME}/"  # Путь к директории с логами
LOG_FILENAME = f"{SCRIPT_NAME}_{current_time}.log"

NET_LOG_PATH = os.path.join(LOG_DIRECTORY, LOG_FILENAME)
LOCAL_LOG_PATH = f"local_logs/{SCRIPT_NAME}_{current_time}.log"

logger = setup_logger(LOCAL_LOG_PATH, level_console="INFO", level_file="DEBUG",
                      net_log_path=NET_LOG_PATH)

BITRIX_CHAT_ID = 'chat139483'

bitrix_bot = BitrixBot(api_url='https://case-place.bitrix24.ru/rest/615/uxbt5t13tcg3rqc5/',
                       bot_id=413,
                       client_id='',
                       folder='own')

PATH_TOKENS = "M:/Pricing/ВБ/tokens/WB.xlsx"
COLORS = {'серый': 'D1CFD7', 'красный': 'FEE0E0', 'фиолетовый': 'ECDAFF', 'синий': 'E4EAFF', 'зеленый': 'DEF1DD', 'желтый': 'FFECC7',}
CHANK_SIZE = [10_000, 50_000, 100_000, 500_000]

# Содержимое CA.pem
CA_PEM_CONTENT = """-----BEGIN CERTIFICATE-----

-----END CERTIFICATE-----"""

# Глобальная переменная для пути к сертификату
_CA_CERT_PATH = None

# =========================================== ФУНКЦИИ ПОДКЛЮЧЕНИЯ К БД ===============================
def setup_ca_certificate():
    """Инициализация CA-сертификата при старте приложения"""
    global _CA_CERT_PATH
    
    try:
        # Создаем постоянный временный файл
        fd, path = tempfile.mkstemp(suffix='.pem')
        with os.fdopen(fd, 'wb') as tmp:
            tmp.write(CA_PEM_CONTENT.encode('ascii'))
        
        # Устанавливаем безопасные права
        os.chmod(path, 0o600)
        _CA_CERT_PATH = path
        logger.info(f"CA certificate created at: {_CA_CERT_PATH}")

        # Регистрируем удаление при выходе
        atexit.register(cleanup_ca_certificate)
        
    except Exception as e:
        logger.error(f"Certificate creation failed: {str(e)}")
        raise RuntimeError("CA certificate initialization error")

def cleanup_ca_certificate():
    """Удаление CA-сертификата"""
    if _CA_CERT_PATH and os.path.exists(_CA_CERT_PATH):
        try:
            os.unlink(_CA_CERT_PATH)
            logger.info("CA certificate removed")
        except Exception as e:
            logger.warning(f"Error removing certificate: {str(e)}")

def get_database_connection(max_retries = 6):
    """Безопасное подключение к БД с проверкой сертификата"""
    if not _CA_CERT_PATH or not os.path.exists(_CA_CERT_PATH):
        raise FileNotFoundError("CA certificate not initialized")
    
    for attempt in range(max_retries):
        logger.debug(f"Attempt {attempt+1}/{max_retries} : Connecting to DB with cert: {_CA_CERT_PATH}")
        if os.path.exists(_CA_CERT_PATH):
            logger.debug(f"Cert size: {os.path.getsize(_CA_CERT_PATH)} bytes")
            with open(_CA_CERT_PATH, 'rb') as f:
                logger.debug(f"First 150 bytes of cert: {f.read(150)}")
        try:
            connection = psycopg2.connect(
                host='', # чувствительная инфа
                dbname='cpdb001',
                user='wb_manager',
                password='', # чувствительная инфа
                sslrootcert=_CA_CERT_PATH.replace('\\', '/'),
                sslmode='verify-ca',
                port='5432'
            )
            return connection
        
        except psycopg2.OperationalError as e:
            logger.debug(f"Connection failed: {str(e)}")
            logger.debug(f"Using certificate at: {_CA_CERT_PATH}")
            if attempt + 1 == max_retries:
                raise
            time.sleep(2)
        except UnicodeDecodeError as error:
            logger.debug(f"Ошибка: {error}. Попытка {attempt+1}/{max_retries}")
            logger.debug(f"Using certificate at: {_CA_CERT_PATH}")
            if attempt+1 == max_retries:
                raise
            cleanup_ca_certificate()
            setup_ca_certificate()

def execute_select(query : str) -> list[tuple]:
    """
    Выполняет SQL SELECT-запрос и возвращает данные.

    Args:
        query (str): SQL-запрос на чтение данных.

    Returns:
        list[tuple]: Список строк (кортежей) с результатами выборки.
                     Возвращает -1 в случае ошибки.
    """
    logger.debug(f"[execute_select] Выполняю запрос: {query}")
    try:
        connection = get_database_connection()
        cursor = connection.cursor()
        cursor.execute(query)
        data = cursor.fetchall()
        cursor.close()
        connection.close()
        logger.debug(f"[execute_select] Запрос выполнен")
        return data
    except:
        logger.exception(f"[execute_select] Ошибка выполнения SELECT запроса : {query}")
        return -1
    finally:
        if cursor:
            cursor.close()
        if connection:
            connection.close()

# ============================================= ФУНКЦИЯ ЗАПРОС К БД =====================================
def get_tags_from_db(nms: list) -> pd.DataFrame:
    """Возвращает все значения характеристики из БД таблицы all_supply_table"""
    
    nms_str = ', '.join([str(nm) for nm in nms])
    
    query = f"""
    SELECT
        wr.ip,
        wr.nm_id AS nm,
        wr.tags
    FROM wb_product_report wr
    WHERE wr.nm_id IN ({nms_str})
    """
    
    setup_ca_certificate()
    result = execute_select(query)
    
    if not result:
        return pd.DataFrame()
    
    list_from_db = []
    
    for row in result:
        ip = row[0]
        nm = row[1]
        
        try:
            tags = json.loads(row[2]) if row[2] else []
        except (json.JSONDecodeError, TypeError):
            tags = []
        
        if tags:
            for tag in tags:
                tag_id = tag.get('id')
                tag_name = tag.get('name')
                item = {'ip': ip, 'nm': nm, 'tag_id': tag_id, 'tag_name': tag_name}
                list_from_db.append(item)
        elif not tags:
            item = {'ip': ip, 'nm': nm, 'tag_id': '', 'tag_name': ''}
            list_from_db.append(item)   
    logger.debug(f"Получили из БД количество: {len(list_from_db)}")
    return pd.DataFrame(list_from_db)

# ============================================= ОСНОВНЫЕ КЛАССЫ =====================================
class ExcelFileProcessor:
    """
    Класс для обработки входного Excel-файла.
    
    Ожидаемая структура файла:
    - Обязательная колонка: "nm"
    """
    
    def __init__(self, file_path: str):
        """
        Args:
            file_path: путь к Excel-файлу
        """
        self.file_path = Path(file_path)
        self.df = None
        self._load()
        self._validate()
        
    def _load(self):
        """Загружает Excel-файл"""
        if not self.file_path.exists():
            logger.error(f"Файл не найден: {self.file_path}")
            raise FileNotFoundError(f"Файл не найден: {self.file_path}")
        
        self.df = pd.read_excel(self.file_path)
        try:
            self.df.columns = self.df.columns.str.lower()
        except Exception as e:
            raise TypeError(f'Колонки указаны неверно! Ошибка: {e}')
        logger.info(f"Загружен файл {self.file_path.name}: {len(self.df)} строк, {len(self.df.columns)} колонок")
    
    def _validate(self) -> None:
        """
        Проверяет наличие обязательных колонок и корректность данных.
            
        """
        errors = []
        
        # 1. Проверка обязательных колонок
        required = ['nm']
        for col in required:
            if col not in self.df.columns:
                errors.append(f"Отсутствует обязательная колонка: '{col}'")

        # 1. Проверка колонки nm на пустые значения
        if 'nm' in self.df.columns:
            articul_col = self.df['nm']
            empty_mask = articul_col.isna() | (articul_col.astype(str).str.strip() == '')
            if empty_mask.any():
                bad_indices = articul_col.index[empty_mask].tolist()[:10]
                errors.append(f"Колонка 'nm' содержит пустые значения (индексы: {bad_indices})")
        
        if errors:
            for error in errors:
                logger.error(error)
            logger.warning(f"Валидация Excel файла не пройдена!")
            raise ValueError("\n".join(errors))
        
        logger.info(f"Валидация Excel файла пройдена {len(self.df)} строк, {len(self.df.columns)} колонок")
    
    def get_nms_list_from_excel(self) -> list:
        """Возвращает данные из Excel в виде списка

            Returns: [443741469, 443741474]
        """
        
        return self.df['nm'].tolist()

class WbAuth:
    """Класс для получения токенов WB из Excel"""
    
    def __init__(self, tokens_path: str):
        self.tokens_path = Path(tokens_path)
        self._tokens_df = None
        self._load_tokens()
    
    def _load_tokens(self):
        """Загружает токены из Excel"""
        if not self.tokens_path.exists():
            raise FileNotFoundError(f"Файл токенов не найден: {self.tokens_path}")
        
        self._tokens_df = pd.read_excel(self.tokens_path)
        logger.info(f"Загружено {len(self._tokens_df)} записей токенов")
    
    def get_credentials(self, shop_name: str) -> Dict[str, any]:
        """Возвращает shop_name и new_token по названию ИП"""
        
        # Поиск по имени
        mask = self._tokens_df['shop_name'] == shop_name
        matched = self._tokens_df[mask]
        
        if matched.empty:
            available = self._tokens_df['shop_name'].tolist()
            raise ValueError(f"ИП '{shop_name}' не найден. Доступные: {available}")
        
        row = matched.iloc[0]
        return {
            'shop_name': str(row['shop_name']),
            'new_token': str(row['new_token']).strip(),
        }

class WbAPIClient:
    """Клиент для Ozon API"""
    
    BASE_URL = "https://content-api.wildberries.ru"
    
    def __init__(self, new_token: str, max_retries: int = 5):
        self.api_key = new_token
        self.max_retries = max_retries
        
        self.session = requests.Session()
        self.session.headers.update({
            'Authorization': new_token,
            'Content-Type': 'application/json'
        })
    
    def _request(
        self,
        method: str,
        endpoint: str,
        data: Optional[Dict] = None,
        params: Optional[Dict] = None,
    ) -> Dict[str, Any]:
        """Выполняет запрос к API"""
        if not endpoint.startswith('/'):
            endpoint = f'/{endpoint}'
        
        url = f"{self.BASE_URL}{endpoint}"
        logger.debug(f"Запрос к URL: {url}")
        
        for attempt in range(self.max_retries):
            try:
                response = self.session.request(
                    method=method.upper(),
                    url=url,
                    json=data,
                    params=params,
                    timeout=30
                )
                
                # Успех (WB для некоторых методов может вернуть 200 или 204)
                if response.status_code in (200, 204):
                    return response.json() if response.text else {}
                
                # 429 Too Many Requests
                if response.status_code == 429:
                    delay = min(20, 0.5 * 2**attempt)
                    logger.warning(
                        f"Лимит запросов (429): {response.text}. "
                        f"Повтор через {delay} сек. Попытка [{attempt+1}/{self.max_retries}]"
                    )
                    time.sleep(delay)
                    continue
                
                # 400 Bad Request — запрос неверный, повторять бессмысленно, пропускаем
                if response.status_code == 400:
                    try:
                        error_data = response.json()
                    except ValueError:
                        error_data = {"error": True, "errorText": response.text}
                    
                    logger.error(f"Запрос отклонен WB (HTTP 400), пропускаем. Ответ: {error_data}")
                    return error_data
                            
                # 5xx ошибки сервера
                if 500 <= response.status_code < 600:
                    delay = min(30, 2 ** attempt)
                    logger.warning(
                        f"Ошибка сервера {response.status_code}: {response.text}. "
                        f"Повтор через {delay} сек. Попытка [{attempt+1}/{self.max_retries}]"
                    )
                    time.sleep(delay)
                    continue
                
                # Остальные ошибки (401, 403, 404 и т.д.)
                error_msg = f"HTTP {response.status_code}: {response.text}"
                logger.error(error_msg)
                raise RuntimeError(f"WB API error: {error_msg}")
                
            except (requests.Timeout, requests.ConnectionError) as e:
                delay = min(30, 2 ** attempt)
                logger.warning(f"Сетевая ошибка ({type(e).__name__}), попытка {attempt+1}/{self.max_retries}: {e}")
                time.sleep(delay)
        
        raise RuntimeError(f"Не удалось выполнить запрос к {endpoint} после {self.max_retries} попыток")
    
    def post(self, endpoint: str, data: Dict) -> Dict:
        """POST запрос"""
        return self._request('POST', endpoint, data)
    
    def get(self, endpoint: str) -> Dict:
        """GET запрос"""
        return self._request('GET', endpoint)
    
    def delete(self, endpoint: str) -> Dict:
        """DELETE запрос"""
        return self._request('DELETE', endpoint)

class TagsUpdater:
    """Класс для обновления ярлыков товаров"""
    
    def __init__(self, client):
        self.client = client
        
    def get_list_tags(self):
        """Получаем список ярлыков
        
        Returns: {
            "data": [
            {}
            ],
            "error": false,
            "errorText": "",
            "additionalErrors": ""
            }
        """
        
        logger.debug(f'Отравка, метод: /content/v2/tags')
        response = self.client.get('/content/v2/tags')
        logger.debug(f"Полный ответ АПИ: {response}")
        result = response.get('data')
        
        return result
        
    def add_or_remove_tags(self, nm: int, tags: list) -> dict:
        """
        Добавляет или снимает ярлык с карточки товара.
        
        Args: 
            nm (int): 443741469
            tags (list): [1604111]
        
        {'Брайт Кейс': {443741469: {'tags': [1604111]}, {443741577: {'tags': [1604111]}}}
        
        Returns:
            {
                "data": null,
                "error": false,
                "errorText": "",
                "additionalErrors": null
            }  
        """
        
        data = {"nmID": nm,"tagsIDs": tags}
        logger.debug(f'Отравка, метод: /content/v2/tag/nomenclature/link, data={data}')
        response = self.client.post('/content/v2/tag/nomenclature/link', data)
        logger.debug(f"Полный ответ от АПИ: {response}")
        time.sleep(1)
        return response
    
    def create_tag(self, color: str, name: str) -> dict:
        """
        Создает новый ярлык.
        
        Args: 
            color (str): "D1CFD7"
            name (str): "Sale"
        
        Returns:
            {
                "data": null,
                "error": false,
                "errorText": "",
                "additionalErrors": null
            }  
        """
        
        data = {"color": color, "name": name}
        logger.debug(f'Отравка, метод: /content/v2/tag, data={data}')
        response = self.client.post('/content/v2/tag', data)
        logger.debug(f"Полный ответ от АПИ: {response}")
        return response
    
    def delete_tag(self, tag_id: str) -> dict:
        """Удаляет ярлык
        Args: 
            id_tag (str): "1629829"
        
        Returns:
            {'data': None, 'error': False, 'errorText': '', 'additionalErrors': None}
        """
                
        logger.info(f'Отравка, метод: /content/v2/tag/{tag_id}')
        response = self.client.delete(f'/content/v2/tag/{tag_id}')
        logger.debug(f"Полный ответ от АПИ: {response}")
        return response

def chunks(lst: list, n: int):
    """Разбивает список на чанки по n элементов"""
    for i in range(0, len(lst), n):
        yield lst[i:i + n]

def load_tokens_wb(PATH_TOKENS: str) -> WbAuth:
    """Загружает токены с сетевого диска"""
    # Создаем словарь токенов
    try:
        auth = WbAuth(PATH_TOKENS)
    except Exception as e:
        logger.warning(f'Произошла ошибка связанная с загрузкой токенов с сетевого диска.\nТекст ошибки: {e}\nПроверьте, если ли у вас доступ с сетевому диску!')
        input('\nНажмите Enter для выхода...')
        sys.exit(1)
    
    return auth

def post_tag_by_api(auth: WbAuth, ips: list, color: str, name: str) -> pd.DataFrame:
    """Отправляет ярлык, введенный пользоватем, на ВБ на каждый ИП"""
    status_create_tags = []
    
    for ip in ips:
        try:
            # 1. Безопасное получение учетных данных
            seller = auth.get_credentials(ip)
            if not seller or 'new_token' not in seller:
                raise ValueError(f"Не найден токен 'new_token' для ИП {ip}")
            
            # 2. Инициализация клиентов
            client = WbAPIClient(new_token=seller['new_token'], max_retries=5)
            updater = TagsUpdater(client)
            
            # 3. Выполнение запроса
            create_tag_result = updater.create_tag(color, name)
            tag_id = create_tag_result.get('data')
            # Если метод вернул None или не словарь (защита от неожиданного ответа API)
            if not isinstance(create_tag_result, dict):
                raise TypeError(f"API вернул некорректный тип данных: {type(create_tag_result)}")
            
            # 4. Проверка бизнес-ошибки от самого Wildberries
            if create_tag_result.get('error'):
                errorText = create_tag_result.get('errorText')
                item = {'ip': ip, 'tag_id': tag_id, 'tag_name': name, 'status': 'ERROR', 'errorText': errorText}
            else:
                item = {'ip': ip, 'tag_id': tag_id, 'tag_name': name, 'status': 'OK', 'errorText': ''}
        except Exception as e:
            error_msg = f"Критическая ошибка при запросе POST /content/v2/tags: {str(e)}"
            logger.error(f"Ошибка для ИП {ip}: {error_msg}", exc_info=True)
            
            item = {'ip': ip, 'tag_id': tag_id, 'tag_name': name, 'status': 'ERROR', 'errorText': error_msg}
        
        status_create_tags.append(item)
    
    return pd.DataFrame(status_create_tags)

def get_tags_from_api(auth: WbAuth, ips: str) -> pd.DataFrame:
    """Получает ярлыки по всем ИП"""
    
    result = []
    
    for ip in ips:
        try:
            # 1. Безопасное получение учетных данных
            seller = auth.get_credentials(ip)
            if not seller or 'new_token' not in seller:
                raise ValueError(f"Не найден токен 'new_token' для ИП {ip}")
            
            # 2. Инициализация клиентов
            client = WbAPIClient(new_token=seller['new_token'], max_retries=5)
            updater = TagsUpdater(client)
            
            # 3. Выполнение запроса
            get_tags_result = updater.get_list_tags()
            
            # Если метод вернул None или не список (защита от неожиданного ответа API)
            if not isinstance(get_tags_result, list):
                raise TypeError(f"API вернул некорректный тип данных: {type(get_tags_result)}")
            
            if get_tags_result:
                for tag in get_tags_result:
                    tag['ip'] = ip
                result.extend(get_tags_result)
        except Exception as e:
            error_msg = f"Критическая ошибка при запросе GET /content/v2/tags: {str(e)}"
            logger.error(f"Ошибка для ИП {ip}: {error_msg}", exc_info=True)
    
    df = pd.DataFrame(result)
    df = df.drop(columns='color')
    df.rename(columns={'id': 'tag_id', 'name': 'tag_name'}, inplace=True)
    new_order = ['ip', 'tag_id', 'tag_name']
    
    return df.reindex(columns=new_order)

def delete_tag_by_api(auth: WbAuth, tag_id: str, df: pd.DataFrame) -> int:
    """Удаляет ярлык"""
    
    result = None
    
    # Ищем ИП 
    df_1_idx = df.set_index('tag_id')

    try:
        ip = df_1_idx.loc[int(tag_id), 'ip']
    except Exception as e:
        logger.error(f'Ошибка удаления ярлыка. Не удалось найти ИП по tag_id: {tag_id}')
    
    try:
        # 1. Безопасное получение учетных данных
        seller = auth.get_credentials(ip)
        if not seller or 'new_token' not in seller:
            raise ValueError(f"Не найден токен 'new_token' для ИП {ip}")
        
        # 2. Инициализация клиентов
        client = WbAPIClient(new_token=seller['new_token'], max_retries=5)
        updater = TagsUpdater(client)
        
        # 3. Выполнение запроса
        delete_tag_result = updater.delete_tag(tag_id)
        
        # Если метод вернул None или не словарь (защита от неожиданного ответа API)
        if not isinstance(delete_tag_result, dict):
            raise TypeError(f"API вернул некорректный тип данных: {type(delete_tag_result)}")
        
        if delete_tag_result:
            if delete_tag_result['error']:
                logger.warning(f"Удаление ярлыка завершилось ошибкой: error: {delete_tag_result['error']}, Текст ошибки: {delete_tag_result['errorText']}")
                result = (delete_tag_result['errorText'], tag_id, ip)
            else:
                result = ('OK', tag_id, ip)
    except Exception as e:
        error_msg = f"Критическая ошибка при запросе DELETE /content/v2/tags: {str(e)}"
        logger.error(f"Ошибка для ИП {ip}: {error_msg}", exc_info=True)
    
    return result

def add_or_pop_tags_main(auth: WbAuth, ip: str, nm: int, tags: list) -> dict:
    """Добавляет или снимает ярлыки""" 
    try:
        # 1. Безопасное получение учетных данных
        seller = auth.get_credentials(ip)
        if not seller or 'new_token' not in seller:
            raise ValueError(f"Не найден токен 'new_token' для ИП {ip}")
        
        # 2. Инициализация клиентов
        client = WbAPIClient(new_token=seller['new_token'], max_retries=5)
        updater = TagsUpdater(client)
        
        # 3. Выполнение запроса
        add_or_remove_tags = updater.add_or_remove_tags(nm, tags)
        
        # Если метод вернул None или не список (защита от неожиданного ответа API)
        if not isinstance(add_or_remove_tags, dict):
            raise TypeError(f"API вернул некорректный тип данных: {type(add_or_remove_tags)}")
    
    except Exception as e:
        error_msg = f"Критическая ошибка при запросе GET /content/v2/tags: {str(e)}"
        logger.error(f"Ошибка для ИП {ip}: {error_msg}", exc_info=True)
    
    return add_or_remove_tags

def save_report_to_reports(df_report: pd.DataFrame, current_time, script_name) -> str:
    """
    Создает папку reports
    Сохраняет ДатаФрейм в папку reports

    Args:
        df_report: DataFrame c  колонками ip, offer_id, task_id, status, error
    Returns:
        str: Путь к сохраненному файлу
    """
    try:
        script_dir = Path(__file__).resolve().parent
    except NameError:
        script_dir = Path.cwd()
        
    # Создаем папку reports
    report_dir = script_dir / "reports"
    report_dir.mkdir(exist_ok=True)
    
    # Формируем имя файла с датой и временем
    filename = f"{script_name}_{current_time}.xlsx"
    file_path = report_dir / filename
    
    df_report.to_excel(file_path, index=False)
    
    return filename, str(file_path)

def send_reports(df_report, current_time, script_name, bitrix_bot, bitrix_chat_id):
    # Сохраняем отчет в папку reports
    filename, file_path = save_report_to_reports(df_report, current_time, script_name)
    logger.info(f"Отчет сохранён: {file_path}")
    
    report_message = f"({script_name})\nУправление ярлыками в карточке товара : \
    {df_report[df_report['status']=='OK'].shape[0]}\nОшибок : \
    {df_report[df_report['status']!='OK'].shape[0]}"
    
    # Отравляем отчет в Битрикс24
    try:
        # Отправка файла
        bitrix_bot.send_file(
            dialog_id=bitrix_chat_id,
            file_path=file_path,
            message=report_message
        )
        logger.info(f"{filename} отправлен в битрикс чат")
        # Удаление файла после отправки
        if os.path.exists(file_path):
            try:
                os.remove(file_path)
                logger.debug(f"Файл {filename} успешно удален")
            except Exception as e:
                logger.debug(f"Ошибка при удалении файла: {str(e)}")
        else:
            logger.error(f"Файл {filename} не найден для удаления")
    except Exception as e:
        logger.error(f"Отправить файл в чат Битрикс24 не удалось. Ошибка={e}")
    
    return True
        
class ExcelValidationError(Exception):
    """Ошибка валидации Excel-файла"""
    pass

class App(ttk.Window):
    def __init__(self):
        super().__init__(themename="litera")
        self.title("Управление ярлыками в карточке товара")
        self.geometry("1300x950")
        self.minsize(
            950, 680
        )  # Защита от слишком сильного сжатия окна (адаптивность)
        
        # Настройка общих шрифтов для таблиц и виджетов
        self.style.configure("Treeview", rowheight=28, font=("Segoe UI", 9))
        self.style.configure(
            "Treeview.Heading", font=("Segoe UI", 9, "bold")
        )
        self.style.configure("TLabelframe.Label", font=("Segoe UI", 10, "bold"))
        
        self._executor = ThreadPoolExecutor(max_workers=2)
        self._busy = False # общий флаг для всех кнопок
        # Получаем ЭК WbAuth с токенами
        self.auth = load_tokens_wb(PATH_TOKENS)
        self.file_path = None # путь к выбранному файлу
        self.df_from_excel = None # данные из Excel
        self.df_from_api = None # данные из API
        self.nms_for_db = None # список номенклатур для запроса к БД (это номенклатуры, которые мы получили из Excel файла. Не факт, что о них есть информация в БД!)
        self.nms_for_api = None # список номенклатур для запроса к API (это номенклатуры, которые мы получили из БД - они реально существуют в системе)
        self.ips = None # список магазинов
        self.name_and_color = [] # список имен и цветов введеных пользователем
        self.status_create_tags = [] # список для отчета в Битрикс24
        self.count_tags = 0 # колличество отправленных тегов/номенклатур/запросов
         
       # Основной контейнер с отступами от краев окна
        main_container = ttk.Frame(self, padding=15)
        main_container.pack(fill="both", expand="yes")

        # Настраиваем адаптивность строк основного контейнера:
        # 0 (Шаг 1) и 1 (Шаг 2) занимают столько места, сколько нужно
        # 2 (Шаг 3 - таблицы) растягивается на всю оставшуюся высоту (weight=1)
        main_container.rowconfigure(2, weight=1)
        main_container.columnconfigure(0, weight=1)

        # =========================================================================
        # ШАГ 1: ЗАГРУЗКА ИСХОДНЫХ ДАННЫХ
        # =========================================================================
        frame_top = ttk.Labelframe(
            main_container,
            text=" Шаг 1. Загрузка исходных данных ",
            padding=12,
            bootstyle="primary",
        )
        frame_top.grid(row=0, column=0, sticky="ew", pady=(0, 12))
        frame_top.columnconfigure(0, weight=1)

        self.file_entry = ttk.Entry(frame_top, font=("Segoe UI", 10))
        self.file_entry.grid(row=0, column=0, sticky="ew", padx=(0, 10))
        self.file_entry.insert(0, "Файл Excel не выбран...")
        self.file_entry.config(state="readonly")

        btn_browse = ttk.Button(
            frame_top,
            text="📂 Обзор...",
            command=self.choose_file,
            bootstyle="secondary-outline",
            width=14,
        )
        btn_browse.grid(row=0, column=1, padx=(0, 8))

        self.load_btn = ttk.Button(
            frame_top,
            text="🚀 Загрузить в систему",
            command=self.on_load,
            state="disabled",
            bootstyle="primary",
            width=22,
        )
        self.load_btn.grid(row=0, column=2)

        # =========================================================================
        # ШАГ 2: ПАНЕЛЬ УПРАВЛЕНИЯ ЯРЛЫКАМИ (3 равные адаптивные карточки)
        # =========================================================================
        console_frame = ttk.Labelframe(
            main_container,
            text=" Шаг 2. Управление ярлыками ",
            padding=12,
            bootstyle="info",
        )
        console_frame.grid(row=1, column=0, sticky="ew", pady=(0, 12))

        # uniform="cards" гарантирует, что все 3 колонки всегда будут строго одинаковой ширины
        for col in range(3):
            console_frame.columnconfigure(col, weight=1, uniform="cards")

        # --- КАРТОЧКА 1: Создание ярлыка ---
        card_create = ttk.Labelframe(
            console_frame, text="➕ Создание нового ярлыка", padding=10
        )
        card_create.grid(row=0, column=0, sticky="nsew", padx=(0, 8))

        self.frame_entry_name, self.get_name = self._make_entry(
            card_create, "Имя ярлыка:"
        )
        self.frame_entry_name.pack(fill="x", pady=(0, 6))

        self.frame_combo_color, self.get_color = self._make_combo(
            card_create, "Цвет ярлыка:", list(COLORS.keys())
        )
        self.frame_combo_color.pack(fill="x", pady=(0, 12))

        # Кнопка прижата к низу карточки
        self.create_tag_btn = ttk.Button(
            card_create,
            text="Создать ярлык",
            command=self.create_tag,
            state="disabled",
            bootstyle="success",
        )
        self.create_tag_btn.pack(side="bottom", fill="x", ipady=3)

        # --- КАРТОЧКА 2: Удаление ярлыка ---
        card_delete = ttk.Labelframe(
            console_frame, text="🗑 Удаление ярлыка", padding=10
        )
        card_delete.grid(row=0, column=1, sticky="nsew", padx=4)

        self.frame_combo_tag_id, self.get_tag_id = self._make_combo(
            card_delete, "ID ярлыка для удаления:"
        )
        self.frame_combo_tag_id.pack(fill="x", pady=(0, 12))

        # Небольшая подсказка для заполнения пространства и ясности интерфейса
        lbl_del_hint = ttk.Label(
            card_delete,
            text="Внимание: ярлык будет удален из системы безвозвратно.",
            font=("Segoe UI", 8),
            foreground="#6c757d",
            wraplength=280,
        )
        lbl_del_hint.pack(fill="x", pady=4)

        self.delete_tag_btn = ttk.Button(
            card_delete,
            text="Удалить ярлык",
            command=self.on_delete,
            state="disabled",
            bootstyle="danger-outline",
        )
        self.delete_tag_btn.pack(side="bottom", fill="x", ipady=3)

        # --- КАРТОЧКА 3: Массовая привязка / снятие ---
        card_mass = ttk.Labelframe(
            console_frame, text="🔗 Массовые операции с товарами", padding=10
        )
        card_mass.grid(row=0, column=2, sticky="nsew", padx=(8, 0))

        self.frame_add_or_pop, self.get_add_or_pop = self._make_multilistbox(
            card_mass, "Выберите ID ярлыков:"
        )
        self.frame_add_or_pop.pack(fill="both", expand="yes", pady=(0, 8))

        # Нижняя строка внутри карточки: Чанк + Кнопка в один ряд
        mass_bottom_row = ttk.Frame(card_mass)
        mass_bottom_row.pack(side="bottom", fill="x")
        mass_bottom_row.columnconfigure(1, weight=1)

        self.frame_combo_chunk, self.get_chunk = self._make_combo(
            mass_bottom_row, "Чанк:", CHANK_SIZE
        )
        self.frame_combo_chunk.grid(row=0, column=0, sticky="w", padx=(0, 8))

        self.add_or_pop_btn = ttk.Button(
            mass_bottom_row,
            text="Применить к товарам",
            command=self.on_add_or_pop,
            state="disabled",
            bootstyle="info",
        )
        self.add_or_pop_btn.grid(row=0, column=1, sticky="sew", ipady=3)

        # =========================================================================
        # ШАГ 3: МОНИТОРИНГ БАЗЫ ДАННЫХ И API (Адаптивные таблицы)
        # =========================================================================
        table_frame = ttk.Labelframe(
            main_container,
            text=" Шаг 3. Мониторинг базы данных и API ",
            padding=10,
        )
        table_frame.grid(row=2, column=0, sticky="nsew")

        paned = ttk.Panedwindow(table_frame, orient="horizontal")
        paned.pack(fill="both", expand="yes")

        self.tree_1 = self._make_panel(paned, "Список ярлыков по NM из БД:")
        self.tree_2 = self._make_panel(paned, "Список ярлыков по ИП из API:")

        # =========================================================================
        # СТАТУС-БАР (Нижняя панель)
        # =========================================================================
        status_bar = ttk.Frame(self, padding=(15, 6), bootstyle="secondary")
        status_bar.pack(side="bottom", fill="x")

        self.status = ttk.Label(
            status_bar,
            text="● Файл не загружен",
            font=("Segoe UI", 9, "bold"),
            bootstyle="danger",  # Красный текст статуса; при загрузке в коде можно менять на bootstyle="success"
        )
        self.status.pack(side="left")
        
        # --- Переключатель тем справа в статус-баре ---
        self.is_dark_var = tk.BooleanVar(value=False)
        self.theme_toggle = ttk.Checkbutton(
            status_bar,
            text="☀️ Светлая тема",
            variable=self.is_dark_var,
            command=self.toggle_theme,
            bootstyle="info-round-toggle",
        )
        self.theme_toggle.pack(side="right")

        # Вызываем настройку шрифтов при старте
        self._apply_custom_styles()
    
    def _apply_custom_styles(self):
        """Применяет общие шрифты и цвета выделения в зависимости от текущей темы."""
        self.style.configure("Treeview", rowheight=28, font=("Segoe UI", 9))
        self.style.configure("Treeview.Heading", font=("Segoe UI", 9, "bold"))
        self.style.configure("TLabelframe.Label", font=("Segoe UI", 10, "bold"))

        # Подстраиваем цвет выделения строк в списке ярлыков под светлую или темную тему
        if hasattr(self, "multilist_tree"):
            if self.is_dark_var.get():
                self.multilist_tree.tag_configure(
                    "selected", background="#1d4ed8", foreground="#ffffff"
                )
            else:
                self.multilist_tree.tag_configure(
                    "selected", background="#cfe2ff", foreground="#084298"
                )
    
    def _run_async(self, work, on_success, on_error=None, button=None):
        """work() — блокирующая функция в фоне (возвращает результат)
         on_success(result) — в главном потоке
         on_error(exc)     — в главном потоке (опционально)
        """
        if self._busy:
            return
        self._busy = True
        prev_text = button["text"] if button else None
        if button:
            button.configure(state="disabled", text="Загрузка...")
        self.configure(cursor="watch")

        def _job():
            try:
                result = work()
                self.after(0, lambda: _done(result, None))
            except Exception as e:
                self.after(0, lambda err=e: _done(None, err))

        def _done(result, err):
            self._busy = False
            if button:
                button.configure(state="normal", text=prev_text)
            self.configure(cursor="")
            if err is not None:
                if on_error:
                    on_error(err)
                else:
                    messagebox.showerror("Ошибка", str(err))
            else:
                on_success(result)

        self._executor.submit(_job)
    
    def _make_entry(self, parent, label, default=''):
        """Entry для имени"""
        # Убираем внутренний pack(), будем упаковывать фрейм снаружи
        frame = ttk.Frame(parent)
        # Размещаем метку сверху, чтобы структура была как у комбобокса
        ttk.Label(frame, text=label).pack(anchor="w", pady=(0, 2))
        entry = ttk.Entry(frame)
        # expand=True и fill=tk.X заставляют текстовое поле занимать всё свободное место во фрейме
        entry.pack(fill=tk.X, expand=True)
        entry.insert(0, default)
        
        # Вовращаем элемент и его контейнер 
        return frame, entry
    
    def _make_combo(self, parent, label: str, values: list = None):
        """Combobox для цвета и ID ярлыков"""
        if values is None:
            values = []
        
        frame = ttk.Frame(parent)
        ttk.Label(frame, text=label).pack(anchor="w", pady=(0, 2))
        
        var = tk.StringVar()
        combo = ttk.Combobox(
            frame,
            textvariable=var,
            values=values,
            state="readonly",
        )
        # expand=True и fill=tk.X растягивают комбобокс на всю ширину фрейма
        combo.pack(fill=tk.X, expand=True)
        
        return frame, combo

    def toggle_theme(self):
        """Переключает интерфейс между светлой ('litera') и темной ('darkly') темой."""
        if self.is_dark_var.get():
            self.style.theme_use("darkly")
            self.theme_toggle.config(text="🌙 Темная тема")
        else:
            self.style.theme_use("litera")
            self.theme_toggle.config(text="☀️ Светлая тема")

        self._apply_custom_styles()
    
    def choose_file(self):
        """Загружаем файл и его валидируем"""
        path = filedialog.askopenfilename(
            title="Выберите файл Excel",
            filetypes=[("Excel files", "*.xlsx *.xls"), ("All files", "*.*")]
        )
        if not path:
            return

        # Простая проверка расширения
        if not path.lower().endswith((".xlsx", ".xls")):
            messagebox.showerror("Ошибка", "Выберите файл Excel (.xlsx или .xls)")
            return

        if not os.path.isfile(path):
            messagebox.showerror("Ошибка", "Файл не найден")
            return
        
        try:
            processor = ExcelFileProcessor(path)
        except ExcelValidationError as e:
            messagebox.showerror("Ошибка валидации", str(e))
            return
        except Exception as e:
            messagebox.showerror("Ошибка", f"Не удалось открыть файл:\n{e}")
        
        self.nms_for_db = processor.get_nms_list_from_excel()
        
        self.file_path = path
        self.file_entry.config(state="normal")
        self.file_entry.delete(0, tk.END)
        self.file_entry.insert(0, path)
        self.file_entry.config(state="readonly")

        # Разблокируем кнопку Загрузка
        self.load_btn.config(state="normal")
        self.status.config(text="● Данные успешно загружены", bootstyle="success")
    
    def load_dataframe(self, tree: ttk.Treeview, df: pd.DataFrame, max_rows: int = 500):
        """Заполняет Treeview данными из DataFrame."""
        # Очистить старые данные
        tree.delete(*tree.get_children())    
        # Колонки
        tree["columns"] = list(df.columns)
        for col in df.columns:
            tree.heading(col, text=str(col))
            tree.column(col, width=120, anchor="w")
        # Строки
        for _, row in df.head(max_rows).iterrows():
            tree.insert("", "end", values=tuple(row))
    
    def on_add_or_pop(self):
        """Добавляет или убирает ярлыки"""
        
        # 1. Сбор данных из интерфейса (в Главном потоке)
        try:
            tags = self.get_add_or_pop()
            chunk_size_raw = self.get_chunk.get() 
        except Exception as e:
            logger.error(f'Не удалось получить ярлыки или размер чанка: {e}')
            messagebox.showerror("Ошибка", "Не удалось получить ярлыки или размер чанка!")
            return
        
        if not tags:
            messagebox.showerror("Ошибка", "Необходимо выбрать ID из списка!")
            return

        try:
            chunk_size = int(chunk_size_raw)
        except (ValueError, TypeError):
            logger.error(f"Размер чанка должен быть целым числом! Получено: {chunk_size_raw}")
            messagebox.showerror("Ошибка", "Размер чанка должен быть целым числом!")
            return
        
        self.count_tags = 0
        
        # 2. Фоновое рабочее тело
        def work():
            try:
                df_idx = self.df_from_excel.set_index("nm")
            except Exception as e:
                logger.error(f'ERROR {e}')
                raise e
            
            tags_for_excel = ', '.join(map(str, tags))
            
            # Пробегаем по ВСЕМ чанкам
            for i, chunk in enumerate(chunks(self.nms_for_api, chunk_size), start=1):
                chunk_items = []
                for nm in chunk:
                    try:
                        ip = df_idx.loc[nm, "ip"]
                    except Exception as e:
                        logger.error(f'ERROR {e}')
                        raise e
                    result = add_or_pop_tags_main(self.auth, ip, nm, tags)
    
                    item = {
                        'ip': ip, 
                        'nm': nm, 
                        'tags': tags_for_excel, 
                        'status': 'OK' if not result["error"] else 'ERROR', 
                        'errorText': result.get('errorText', '') if result["error"] else ''
                    }
                    chunk_items.append(item)
                
                self.count_tags += len(chunk)
                
                # Отправляем промежуточный отчёт по чанку в Битрикс24
                df_report = pd.DataFrame(chunk_items)
                send_reports(
                    df_report=df_report,
                    current_time=current_time,
                    script_name=f'Добавление_или_снятие_{SCRIPT_NAME}_часть_{i}',
                    bitrix_bot=bitrix_bot,
                    bitrix_chat_id=BITRIX_CHAT_ID,
                )
            
            # Возвращаем количество, чтобы обработать в on_success
            return self.count_tags
            
        # 3. Отправляем задачу в пул потоков
        self._run_async(
            work=work,
            on_success=self._on_add_or_pop_done,
            button=self.add_or_pop_btn,
        )

    def _on_add_or_pop_done(self, total_processed):
        """Срабатывает в главном потоке после завершения работы work()"""
        messagebox.showinfo(
            title="Успех",
            message=f"Обработка завершена! Всего обработано номенклатур: {total_processed}.\nОтчет успешно отправлен в Bitrix24."
        )
                    
    def on_delete(self):
        """Удаляет ярлык по ID"""
        
        tag_id = self.get_tag_id.get()
        
        if not tag_id:
            messagebox.showerror(
                title="Ошибка",
                message="ID ярлыка не выбран!",
            )
            return
        
        # Отправляем на ВБ
        self._run_async(
            work=partial(delete_tag_by_api, self.auth, tag_id, self.df_from_api),
            on_success=self._on_delete_done,
            button=self.delete_tag_btn,
        )
    
    def _on_delete_done(self, result):
        """Получаем результат удаления"""
        status, tag_id, ip = result
        
        if status == 'OK':
            messagebox.showinfo(
                title="Успех",
                message=f"Ярлык {tag_id} удален. ИП={ip}.",
            )
            return
        
        elif status != 'OK':
            messagebox.showerror(
                title="Ошибка",
                message=f"Ярлык {tag_id} НЕ удален. ИП={ip}. Ошибка: {status}",
            )
            return
    
    def on_load(self):
        """Отравляем запросы к БД"""
        
        if not self.nms_for_db:
            messagebox.showerror(
                title="Ошибка",
                message="В выбранном файле Excel в колонке nm, нет данных",
            )
            return
        
        def work():
            try:
                df_from_db = get_tags_from_db(self.nms_for_db)
            except Exception as e:
                raise RuntimeError(f'Ошибка БД: {e}') from e
            
            if df_from_db.empty:
                return 'ERROR Не удалось получить данные из БД'
            
            self.ips = df_from_db['ip'].unique().tolist()
            
            try:
                df_from_api = get_tags_from_api(self.auth, self.ips)
            except Exception as e:
                raise RuntimeError(f'Ошибка API: {e}') from e
            
            return df_from_db, df_from_api
        
        self._run_async(
            work=work,
            on_success=self._on_load_done,
            button=self.load_btn,
        )
    
    def _on_load_done(self, result):
        """Загружает DataFrame в панели предпросмотра"""
        
        if isinstance(result, str):
            messagebox.showerror(
                title="Ошибка",
                message=result,
            )
            return
        
        df_from_db, df_from_api = result
        
        self.df_from_excel = df_from_db
        self.nms_for_api = df_from_db['nm'].unique().tolist()
        self.df_from_api = df_from_api
        self.load_dataframe(self.tree_1, df_from_db)
        self.load_dataframe(self.tree_2, df_from_api)
        
        # Разблокируем кнопку Создать
        self.create_tag_btn.config(state="normal")
        # Разблокируем кнопку Удалить
        self.delete_tag_btn.config(state="normal")
        # Разблокируем кнопку Добавить\Убрать
        self.add_or_pop_btn.config(state="normal")
        
        # Получаем данные для боксов
        pairs = list(zip(df_from_api['tag_id'], df_from_api['tag_name']))
        tag_ids = df_from_api['tag_id'].tolist()
        # ------------------- Заполняем комбобокс Удаления ------------------------
        # Активируем комбобокс удаления (переводим в режим "только чтение")
        self.get_tag_id.config(state="readonly")
        # Закачиваем в комбобокс новые значения
        self.get_tag_id['values'] = tag_ids
        # Автоматически выбираем первый элемент из списка
        if tag_ids:
            self.get_tag_id.current(0)
        
        # ------------------- Заполняем мультикомбобокс Добавить\Убрать ------------------------
        self.frame_add_or_pop.set_values(pairs)
        
    def _on_create_done(self, result):
        """Отправляет DataFrame в чат Битрикс24"""
        
        if not result.empty:
            messagebox.showinfo(
                title="Успех",
                message=f"Создали новый ярлык. Его id={result['tag_id'][0]}.\nОтчет будет направлен в Bitrix24"
            )
        elif result.empty:
            messagebox.showerror(
                title="Ошибка",
                message=f"Не удалось создать ярлык!"
            )
            return
        
        logger.info(f'Пытаемся отправить датафрейм в битрикс')
        
        send_result = send_reports(
                df_report=result,
                current_time=current_time,
                script_name=f'Создание_ярлыка_{SCRIPT_NAME}',
                bitrix_bot=bitrix_bot,
                bitrix_chat_id=BITRIX_CHAT_ID,
            )
        if send_result:
            messagebox.showinfo(
                title="Успех",
                message=f"Успешно отправили отчет в Bitrix24"
            )
            return
        
    def create_tag(self):
        """Создает ярлык для каждого ИП"""
        
        if self.df_from_excel.empty:
            messagebox.showerror(
                title="Ошибка",
                message="Выбранный файл Excel пуст!",
            )
            return
        
        color = self.get_color.get()
        name = self.get_name.get()

        if not color:
            messagebox.showerror(
                title="Ошибка",
                message="Выберите цвет!",
            )
            return
        
        if not name:
            messagebox.showerror(
                title="Ошибка",
                message="Заполните имя ярлыка!",
            )
            return
        
        # Получаем код цвета.
        color = COLORS.get(color, 'FEE0E0')
        
        # Сохраняем цвет и имя
        self.name_and_color.append({color: name})
        
        if not self.ips:
            logger.error(f"Не удалось получить ИП из датафрейма")
            messagebox.showerror(
                title="Ошибка",
                message="Не удалось получить ИП из БД!",
            )
            return
        
        # Отправляем на ВБ для каждого ИП
        self._run_async(
            work=partial(post_tag_by_api, self.auth, self.ips, color, name),
            on_success=self._on_create_done,
            button=self.create_tag_btn,
        )
    
    def _make_multilistbox(
        self,
        parent,
        label: str,
        values: list = None,
        height: int = 5,
        single: bool = False,
    ):
        """Создает таблицу с 2 колонками (ID и Имя), поиском, счетчиком и мультивыбором."""
        if values is None:
            values = []

        frame = ttk.Frame(parent)

        # --- Верхняя строка: Заголовок + Счетчик + Управление выбором ---
        header_frame = ttk.Frame(frame)
        header_frame.pack(fill="x", pady=(0, 4))

        title_label = ttk.Label(
            header_frame, text=label, font=("Segoe UI", 9, "bold")
        )
        title_label.pack(side="left")
        frame.title_label = title_label

        select_all_var = tk.BooleanVar(value=False)

        # --- Поле поиска (ищет сразу и по ID, и по Имени) ---
        search_var = tk.StringVar()
        search_entry = ttk.Entry(frame, textvariable=search_var)
        search_entry.pack(fill="x", pady=(0, 4))

        # --- Контейнер для Treeview (2 колонки) + скроллбар ---
        list_frame = ttk.Frame(frame)
        list_frame.pack(fill="both", expand=True)

        tree = ttk.Treeview(
            list_frame,
            columns=("id", "name"),
            show="headings",  # Показываем только заголовки колонок без пустого левого отступа
            selectmode="none",  # Управляем выделением сами через теги для удобного клика без Ctrl
            height=height,
        )
        tree.heading("id", text="ID", anchor="w")
        tree.heading("name", text="Имя ярлыка", anchor="w")

        tree.column("id", width=85, minwidth=65, stretch=False, anchor="w")
        tree.column("name", width=180, minwidth=100, stretch=True, anchor="w")

        # Стиль для выделенных строк (подсветка синим)
        tree.tag_configure("selected", background="#cfe2ff", foreground="#084298")

        tree.pack(side="left", fill="both", expand=True)

        sb = ttk.Scrollbar(list_frame, orient="vertical", command=tree.yview)
        sb.pack(side="right", fill="y")
        tree.configure(yscrollcommand=sb.set)

        # Храним данные как список кортежей: [(id, name), ...]
        frame.all_values = []
        selected = set()  # Хранит только выбранные ID

        count_label = ttk.Label(
            header_frame,
            text="(0 / 0)",
            foreground="#6b7280",
            font=("Segoe UI", 9),
        )

        def _normalize_values(raw_values):
            """Приводит входные данные (словарь, кортежи или просто список ID) к виду [(id, name), ...]."""
            if not raw_values:
                return []
            if isinstance(raw_values, dict):
                return list(raw_values.items())
            normalized = []
            for item in raw_values:
                if isinstance(item, (tuple, list)) and len(item) >= 2:
                    normalized.append((item[0], item[1]))
                else:
                    normalized.append((item, ""))
            return normalized

        frame.all_values = _normalize_values(values)

        def update_ui_state():
            total = len(frame.all_values)
            sel_count = len(selected)

            if not single:
                count_label.config(
                    text=f"({sel_count} / {total})",
                    foreground="#2563eb" if sel_count > 0 else "#6b7280",
                    font=("Segoe UI", 9, "bold" if sel_count > 0 else "normal"),
                )
                clear_btn.config(state="normal" if sel_count > 0 else "disabled")

                if not frame.all_values:
                    select_all_var.set(False)
                    return

                visible_iids = tree.get_children()
                visible_ids = [
                    tree.set(iid, "id") for iid in visible_iids
                ]  # Строковые ID для проверки
                selected_str = {str(x) for x in selected}

                if visible_ids and all(vid in selected_str for vid in visible_ids):
                    select_all_var.set(True)
                else:
                    select_all_var.set(False)

        def refresh(filter_text: str = ""):
            tree.delete(*tree.get_children())
            ft = filter_text.strip().lower()

            for tag_id, tag_name in frame.all_values:
                # Фильтруем сразу по двум колонкам
                if (
                    ft
                    and (ft not in str(tag_id).lower())
                    and (ft not in str(tag_name).lower())
                ):
                    continue

                is_sel = tag_id in selected
                tags = ("selected",) if is_sel else ()
                # В качестве iid используем str(tag_id) для быстрого доступа
                tree.insert(
                    "",
                    "end",
                    iid=str(tag_id),
                    values=(tag_id, tag_name),
                    tags=tags,
                )

            update_ui_state()

        # Словарь соответствия str(id) -> оригинальный тип id (int или str)
        def _get_original_id(iid: str):
            for tag_id, _ in frame.all_values:
                if str(tag_id) == iid:
                    return tag_id
            return iid

        def on_select(event):
            row_iid = tree.identify_row(event.y)
            if not row_iid:
                return "break"

            orig_id = _get_original_id(row_iid)

            if single:
                for item in tree.get_children():
                    tree.item(item, tags=())
                selected.clear()
                selected.add(orig_id)
                tree.item(row_iid, tags=("selected",))
                return "break"

            if orig_id in selected:
                selected.discard(orig_id)
                tree.item(row_iid, tags=())
            else:
                selected.add(orig_id)
                tree.item(row_iid, tags=("selected",))

            update_ui_state()
            return "break"

        def toggle_select_all():
            visible_iids = tree.get_children()
            if select_all_var.get():
                for iid in visible_iids:
                    selected.add(_get_original_id(iid))
                    tree.item(iid, tags=("selected",))
            else:
                for iid in visible_iids:
                    selected.discard(_get_original_id(iid))
                    tree.item(iid, tags=())
            update_ui_state()

        def clear_all_selection():
            selected.clear()
            for iid in tree.get_children():
                tree.item(iid, tags=())
            select_all_var.set(False)
            update_ui_state()

        if not single:
            clear_btn = ttk.Button(
                header_frame,
                text="Убрать всё",
                command=clear_all_selection,
                state="disabled",
                bootstyle="secondary-outline",
                padding=(6, 1),
            )
            clear_btn.pack(side="right", padx=(4, 0))

            chk_all = ttk.Checkbutton(
                header_frame,
                text="Все",
                variable=select_all_var,
                command=toggle_select_all,
                bootstyle="primary-round-toggle",  # Современный переключатель из ttkbootstrap
            )
            chk_all.pack(side="right", padx=(4, 2))

            count_label.pack(side="right", padx=(0, 6))

        tree.bind("<Button-1>", on_select)
        search_var.trace_add("write", lambda *_: refresh(search_var.get()))

        def set_values(new_values):
            """Принимает список кортежей [(id, name), ...], словарь {id: name} или просто список [id, ...]."""
            frame.all_values = _normalize_values(new_values)
            selected.clear()
            search_var.set("")
            refresh()

        frame.set_values = set_values
        frame.clear_selection = clear_all_selection

        def get_selected():
            """Возвращает список только ID (с сохранением исходного типа int/str)."""
            return list(selected)

        refresh()
        self.multilist_tree = tree
        return frame, get_selected
            
    def _make_panel(self, parent, title: str) -> ttk.Treeview:
        """Создаёт панель с заголовком, таблицей и скроллбарами."""
        
        frame = ttk.Frame(parent)
        
        # Заголовок
        ttk.Label(frame, text=title, font=("Arial", 11, "bold")).pack(anchor="w", padx=4, pady=2)
        
        # Контейнер для таблицы + скроллбаров
        tree_frame = ttk.Frame(frame)
        tree_frame.pack(fill=tk.BOTH, expand=True)
        
        tree = ttk.Treeview(tree_frame, show="headings")
        vsb = ttk.Scrollbar(tree_frame, orient="vertical", command=tree.yview)
        hsb = ttk.Scrollbar(tree_frame, orient="horizontal", command=tree.xview)
        tree.configure(yscrollcommand=vsb.set, xscrollcommand=hsb.set)
        
        tree.grid(row=0, column=0, sticky="nsew")
        vsb.grid(row=0, column=1, sticky="ns")
        hsb.grid(row=1, column=0, sticky="ew")
        tree_frame.rowconfigure(0, weight=1)
        tree_frame.columnconfigure(0, weight=1)
        
        parent.add(frame, weight=1)
        return tree


if __name__ == "__main__":
    app = App()
    app.mainloop()