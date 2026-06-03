import os
import re
import json
import zipfile
import io
import requests
from datetime import datetime
from urllib.parse import urlparse
from telegram import Update, InputFile
from telegram.ext import Application, CommandHandler, MessageHandler, filters, ContextTypes
import asyncio

# Configuración
TOKEN = os.getenv('TELEGRAM_TOKEN', 'TU_TOKEN_AQUI')
OWNER_ID = os.getenv('OWNER_CHAT_ID', '')

# Diccionario temporal para almacenar datos de usuarios
user_data = {}

# ============= FUNCIONES DEL EXTRACTOR =============

def extract_from_m3u(m3u_content):
    """Extrae URLs y metadatos de un archivo M3U"""
    channels = []
    current_channel = {}
    
    for line in m3u_content.split('\n'):
        line = line.strip()
        if line.startswith('#EXTINF:'):
            # Extraer nombre
            name_match = re.search(r'#EXTINF:[^,]*,?(.*)$', line)
            if name_match:
                current_channel['name'] = name_match.group(1).strip()
            
            # Extraer grupo
            group_match = re.search(r'group-title="([^"]+)"', line)
            if group_match:
                current_channel['group'] = group_match.group(1)
            else:
                current_channel['group'] = 'Sin categoría'
            
            # Extraer logo si existe
            logo_match = re.search(r'tvg-logo="([^"]+)"', line)
            if logo_match:
                current_channel['logo'] = logo_match.group(1)
            
            # Extraer ID si existe
            id_match = re.search(r'tvg-id="([^"]+)"', line)
            if id_match:
                current_channel['id'] = id_match.group(1)
                
        elif line and not line.startswith('#'):
            current_channel['url'] = line
            # Detectar tipo de stream
            if '.m3u8' in line.lower():
                current_channel['type'] = 'HLS'
            elif '.mp4' in line.lower():
                current_channel['type'] = 'MP4'
            else:
                current_channel['type'] = 'TS'
            channels.append(current_channel.copy())
            current_channel = {}
    
    return channels

def extract_from_xtream(host, username, password):
    """Extrae datos de Xtream Codes API"""
    host = host.rstrip('/')
    base_url = f"{host}/player_api.php?username={username}&password={password}"
    
    try:
        resp = requests.get(f"{base_url}&action=get_user_info", timeout=10)
        account_info = resp.json()
        
        resp = requests.get(f"{base_url}&action=get_live_streams", timeout=10)
        live_channels = resp.json() if resp.status_code == 200 else []
        
        resp = requests.get(f"{base_url}&action=get_vod_streams", timeout=10)
        movies = resp.json() if resp.status_code == 200 else []
        
        resp = requests.get(f"{base_url}&action=get_series", timeout=10)
        series = resp.json() if resp.status_code == 200 else []
        
        return {
            'success': True,
            'account_info': account_info,
            'live': live_channels,
            'movies': movies,
            'series': series
        }
    except Exception as e:
        return {
            'success': False,
            'error': str(e)
        }

def check_expiration(account_info):
    """Verifica vencimiento de cuenta"""
    if not account_info:
        return None
    
    exp_date = account_info.get('exp_date', 0)
    if exp_date and exp_date > 0:
        exp_datetime = datetime.fromtimestamp(int(exp_date))
        days_left = (exp_datetime - datetime.now()).days
        return {
            'expires': exp_datetime.strftime('%Y-%m-%d %H:%M:%S'),
            'days_left': days_left,
            'is_active': days_left > 0,
            'status': account_info.get('status', 'Unknown')
        }
    return None

def export_to_json_by_category(channels):
    """Exporta canales por categoría a JSON"""
    categories = {}
    for channel in channels:
        group = channel.get('group', 'Sin categoría')
        if group not in categories:
            categories[group] = []
        categories[group].append(channel)
    
    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zip_file:
        for category, items in categories.items():
            json_data = json.dumps(items, indent=2, ensure_ascii=False)
            safe_name = re.sub(r'[\\/*?:"<>|]', "_", category)
            zip_file.writestr(f"{safe_name}.json", json_data.encode('utf-8'))
        
        full_json = json.dumps(channels, indent=2, ensure_ascii=False)
        zip_file.writestr("full_playlist.json", full_json.encode('utf-8'))
        
        stats = {
            'total_channels': len(channels),
            'categories': len(categories),
            'channels_by_category': {cat: len(items) for cat, items in categories.items()}
        }
        zip_file.writestr("statistics.json", json.dumps(stats, indent=2, ensure_ascii=False))
    
    zip_buffer.seek(0)
    return zip_buffer

def test_url(url):
    """Prueba si una URL está activa"""
    try:
        response = requests.head(url, timeout=5, allow_redirects=True)
        return response.status_code < 400
    except:
        return False

# ============= COMANDOS DEL BOT =============

async def start(update: Update, context: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "🎬 *IPTV Extractor PRO Bot*\n\n"
        "¡Bienvenido! Puedo ayudarte a extraer y organizar listas IPTV.\n\n"
        "📋 *Comandos disponibles:*\n"
        "• `/start` - Mostrar este mensaje\n"
        "• `/help` - Ayuda detallada\n"
        "• `/extract` - Extraer URLs de una lista M3U\n"
        "• `/xtream` - Analizar cuenta Xtream Codes\n"
        "• `/test` - Probar si una URL está activa\n"
        "• `/stats` - Ver estadísticas de tu última extracción\n\n"
        "📤 *Cómo usar:*\n"
        "Envía un archivo .m3u o una URL de lista y la procesaré automáticamente.",
        parse_mode='Markdown'
    )

async def help_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    help_text = (
        "🔧 *Guía de uso*\n\n"
        "*1. Extraer lista M3U:*\n"
        "• Envía un archivo `.m3u` o `.m3u8`\n"
        "• O envía una URL de lista (ej: http://ejemplo.com/lista.m3u)\n\n"
        "*2. Analizar Xtream Codes:*\n"
        "`/xtream host usuario password`\n"
        "Ejemplo: `/xtream http://tudns.com:8080 miUsuario miPassword`\n\n"
        "*3. Probar URL:*\n"
        "`/test URL`\n"
        "Ejemplo: `/test http://ejemplo.com/canal.m3u8`\n\n"
        "*4. Ver estadísticas:*\n"
        "`/stats` - Muestra datos de tu última extracción\n\n"
        "📦 *Formatos soportados:*\n"
        "• M3U / M3U8 (archivo o URL)\n"
        "• Xtream Codes API\n"
        "• HTTP / HTTPS\n\n"
        "⚡️ *Lo que obtienes:*\n"
        "• URLs reales de streams\n"
        "• Información de vencimiento (Xtream)\n"
        "• Archivo ZIP con JSONs por categoría\n"
        "• Canales, películas y series separados"
    )
    await update.message.reply_text(help_text, parse_mode='Markdown')

async def extract_command(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text(
            "❌ Uso: `/extract URL_M3U`\n"
            "Ejemplo: `/extract https://ejemplo.com/lista.m3u`",
            parse_mode='Markdown'
        )
        return
    
    url = context.args[0]
    await update.message.reply_text("🔄 Descargando y procesando lista...")
    
    try:
        response = requests.get(url, timeout=15)
        response.raise_for_status()
        
        channels = extract_from_m3u(response.text)
        
        if not channels:
            await update.message.reply_text("❌ No se encontraron canales en la URL")
            return
        
        user_data[update.effective_user.id] = {
            'channels': channels,
            'timestamp': datetime.now()
        }
        
        await update.message.reply_text(
            f"✅ *Extracción completada*\n\n📺 *Total canales:* {len(channels)}",
            parse_mode='Markdown'
        )
        
        zip_buffer = export_to_json_by_category(channels)
        await update.message.reply_document(
            document=InputFile(zip_buffer, filename=f"iptv_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip"),
            caption=f"✅ Exportación completada - {len(channels)} canales organizados por categoría"
        )
    except Exception as e:
        await update.message.reply_text(f"❌ Error al descargar la URL: {str(e)}")

async def handle_xtream(update: Update, context: ContextTypes.DEFAULT_TYPE):
    args = context.args
    if len(args) < 3:
        await update.message.reply_text(
            "❌ Uso: `/xtream HOST USERNAME PASSWORD`\n"
            "Ejemplo: `/xtream http://tudns.com:8080 usuario contraseña`",
            parse_mode='Markdown'
        )
        return
    
    host = args[0]
    username = args[1]
    password = args[2]
    
    await update.message.reply_text("🔄 Conectando a Xtream Codes API...")
    
    result = extract_from_xtream(host, username, password)
    
    if not result['success']:
        await update.message.reply_text(f"❌ Error al conectar: {result.get('error', 'Desconocido')}")
        return
    
    account_info = result.get('account_info', {})
    live = result.get('live', [])
    movies = result.get('movies', [])
    series = result.get('series', [])
    
    exp_info = check_expiration(account_info)
    
    message = f"✅ *Cuenta Xtream analizada correctamente*\n\n"
    message += f"📺 *Canales en vivo:* {len(live)}\n"
    message += f"🎬 *Películas:* {len(movies)}\n"
    message += f"📺 *Series:* {len(series)}\n"
    
    if exp_info:
        status_emoji = "🟢" if exp_info['is_active'] else "🔴"
        message += f"\n{status_emoji} *Estado:* {exp_info['status']}\n"
        message += f"📅 *Vence:* {exp_info['expires']}\n"
        message += f"⏰ *Días restantes:* {exp_info['days_left']}\n"
    
    user_data[update.effective_user.id] = {
        'xtream': result,
        'timestamp': datetime.now()
    }
    
    zip_buffer = io.BytesIO()
    with zipfile.ZipFile(zip_buffer, 'w', zipfile.ZIP_DEFLATED) as zip_file:
        zip_file.writestr("account_info.json", json.dumps(account_info, indent=2))
        if live:
            zip_file.writestr("live_channels.json", json.dumps(live, indent=2, ensure_ascii=False))
        if movies:
            zip_file.writestr("movies.json", json.dumps(movies, indent=2, ensure_ascii=False))
        if series:
            zip_file.writestr("series.json", json.dumps(series, indent=2, ensure_ascii=False))
    
    zip_buffer.seek(0)
    
    await update.message.reply_text(message, parse_mode='Markdown')
    await update.message.reply_document(
        document=InputFile(zip_buffer, filename=f"xtream_{username}_export.zip"),
        caption=f"📦 Exportación completa - {datetime.now().strftime('%Y-%m-%d %H:%M')}"
    )

async def handle_test(update: Update, context: ContextTypes.DEFAULT_TYPE):
    if not context.args:
        await update.message.reply_text("❌ Uso: `/test URL`", parse_mode='Markdown')
        return
    
    url = context.args[0]
    await update.message.reply_text(f"🔄 Probando URL...")
    
    is_alive = test_url(url)
    if is_alive:
        await update.message.reply_text(f"✅ `{url}`\n\n🟢 *URL activa*", parse_mode='Markdown')
    else:
        await update.message.reply_text(f"❌ `{url}`\n\n🔴 *URL inactiva o no responde*", parse_mode='Markdown')

async def handle_stats(update: Update, context: ContextTypes.DEFAULT_TYPE):
    user_id = update.effective_user.id
    if user_id not in user_data:
        await update.message.reply_text("❌ No hay datos de extracción previos. Envía una lista o usa /extract primero.")
        return
    
    data = user_data[user_id]
    timestamp = data.get('timestamp')
    
    if 'channels' in data:
        channels = data['channels']
        stats = f"📊 *Estadísticas de tu última extracción*\n\n"
        stats += f"📅 *Fecha:* {timestamp.strftime('%Y-%m-%d %H:%M')}\n"
        stats += f"📺 *Total canales:* {len(channels)}\n"
        
        types = {}
        groups = {}
        for ch in channels:
            t = ch.get('type', 'Desconocido')
            types[t] = types.get(t, 0) + 1
            g = ch.get('group', 'Sin categoría')
            groups[g] = groups.get(g, 0) + 1
        
        stats += f"\n*Por tipo:*\n"
        for t, count in types.items():
            stats += f"• {t}: {count}\n"
        
        stats += f"\n*Principales categorías:*\n"
        top_groups = sorted(groups.items(), key=lambda x: x[1], reverse=True)[:5]
        for g, count in top_groups:
            stats += f"• {g[:30]}: {count}\n"
        
        await update.message.reply_text(stats, parse_mode='Markdown')
    
    elif 'xtream' in data:
        xtream_data = data['xtream']
        live = len(xtream_data.get('live', []))
        movies = len(xtream_data.get('movies', []))
        series = len(xtream_data.get('series', []))
        
        stats = f"📊 *Estadísticas de tu cuenta Xtream*\n\n"
        stats += f"📅 *Fecha:* {timestamp.strftime('%Y-%m-%d %H:%M')}\n"
        stats += f"📺 *Canales en vivo:* {live}\n"
        stats += f"🎬 *Películas:* {movies}\n"
        stats += f"📺 *Series:* {series}\n"
        
        exp_info = check_expiration(xtream_data.get('account_info', {}))
        if exp_info:
            stats += f"\n⏰ *Días restantes:* {exp_info['days_left']}\n"
            stats += f"🟢 *Activa:* {'Sí' if exp_info['is_active'] else 'No'}\n"
        
        await update.message.reply_text(stats, parse_mode='Markdown')

async def handle_document(update: Update, context: ContextTypes.DEFAULT_TYPE):
    document = update.message.document
    file_name = document.file_name.lower()
    
    if not (file_name.endswith('.m3u') or file_name.endswith('.m3u8')):
        await update.message.reply_text("❌ Por favor envía un archivo .m3u o .m3u8")
        return
    
    await update.message.reply_text("🔄 Procesando archivo M3U...")
    
    file = await document.get_file()
    file_content = await file.download_as_bytearray()
    m3u_text = file_content.decode('utf-8', errors='ignore')
    
    channels = extract_from_m3u(m3u_text)
    
    if not channels:
        await update.message.reply_text("❌ No se encontraron canales válidos en el archivo")
        return
    
    user_data[update.effective_user.id] = {
        'channels': channels,
        'timestamp': datetime.now()
    }
    
    groups = {}
    for ch in channels:
        group = ch.get('group', 'Sin categoría')
        groups[group] = groups.get(group, 0) + 1
    
    message = f"✅ *Extracción completada*\n\n"
    message += f"📺 *Total canales:* {len(channels)}\n"
    message += f"📁 *Categorías:* {len(groups)}\n"
    message += f"\n📊 *Categorías principales:*\n"
    
    for group, count in sorted(groups.items(), key=lambda x: x[1], reverse=True)[:5]:
        message += f"• {group[:30]}: {count} canales\n"
    
    await update.message.reply_text(message, parse_mode='Markdown')
    
    zip_buffer = export_to_json_by_category(channels)
    await update.message.reply_document(
        document=InputFile(zip_buffer, filename=f"iptv_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip"),
        caption=f"✅ Exportación completada - {len(channels)} canales organizados por categoría"
    )

async def handle_message(update: Update, context: ContextTypes.DEFAULT_TYPE):
    text = update.message.text.strip()
    
    if re.match(r'^https?://', text):
        if '.m3u' in text.lower():
            await update.message.reply_text("🔄 Descargando lista desde URL...")
            try:
                response = requests.get(text, timeout=15)
                response.raise_for_status()
                
                channels = extract_from_m3u(response.text)
                
                if not channels:
                    await update.message.reply_text("❌ No se encontraron canales en la URL")
                    return
                
                user_data[update.effective_user.id] = {
                    'channels': channels,
                    'timestamp': datetime.now()
                }
                
                await update.message.reply_text(
                    f"✅ *Extracción completada*\n\n📺 *Total canales:* {len(channels)}",
                    parse_mode='Markdown'
                )
                
                zip_buffer = export_to_json_by_category(channels)
                await update.message.reply_document(
                    document=InputFile(zip_buffer, filename=f"iptv_export_{datetime.now().strftime('%Y%m%d_%H%M%S')}.zip"),
                    caption=f"✅ Exportación completada - {len(channels)} canales organizados por categoría"
                )
            except Exception as e:
                await update.message.reply_text(f"❌ Error al descargar la URL: {str(e)}")
        else:
            await update.message.reply_text("❌ La URL no parece ser una lista M3U")
    else:
        await update.message.reply_text("❌ No entendí. Envía un archivo .m3u, una URL de lista M3U, o usa /help")

def main():
    app = Application.builder().token(TOKEN).build()
    
    app.add_handler(CommandHandler("start", start))
    app.add_handler(CommandHandler("help", help_command))
    app.add_handler(CommandHandler("extract", extract_command))
    app.add_handler(CommandHandler("xtream", handle_xtream))
    app.add_handler(CommandHandler("test", handle_test))
    app.add_handler(CommandHandler("stats", handle_stats))
    
    app.add_handler(MessageHandler(filters.Document.ALL, handle_document))
    app.add_handler(MessageHandler(filters.TEXT & ~filters.COMMAND, handle_message))
    
    print("🤖 Bot IPTV Extractor iniciado...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)

if __name__ == '__main__':
    main()