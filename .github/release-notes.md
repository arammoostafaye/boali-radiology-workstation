# Boali Radiology Workstation — v1.5.13

نسخهٔ جدید ورک‌استیشن تصویربرداری بیمارستان بوعلی با رفع کامل ۳ باگ کلیدی و امکان به‌روزرسانی آنلاین درجا.

> **English:** Release v1.5.13 of Boali Radiology Workstation. Fixes bone suppression subprocess path resolution on Windows, introduces dual-scale anatomical ROI fracture detection for long bones (fibula/tibia shaft), and enhances radiograph viewport with dedicated Fit-to-Screen controls.

## 🆕 تغییرات و بهبودهای v1.5.13:

1. **حل قطعی خطای ماژول حذف استخوان و تفکیک ریه (Bone Suppression):**
   - رفع خطای `ModuleNotFoundError: No module named 'engines'` با فراخوانی مستقیم و مستقل اسکریپت `_bone_phase.py` در ساب‌پراسس ایزوله ویندوز.
   - تضمین اجرای بدون افت حافظه (OOM Safe) روی تمامی سیستم‌های ۳۲ و ۶۴ بیتی.

2. **تشخیص فوق‌العاده دقیق شکستگی‌های استخوان‌های بلند و نازک‌نی (Fibula / Tibia):**
   - پیاده‌سازی متد تشخیصی دوگانه (`Dual-scale Anatomical ROI Pass`) برای جلوگیری از کشیدگی و فشرده‌شدن استخوان در تصاویر با حاشیه‌های خالی پکس (مثل تصاویر ۳۰۷۲×۳۰۷۲).
   - تشخیص کورتکس و خطوط شکستگی جابجاشده شفت فبولا با بالاترین دقت.

3. **ارتقای ویوور رادیوگرافی و کنترل ابعاد تصویر:**
   - اضافه شدن دکمهٔ اختصاصی **Fit** و رفع محدودیت ارتفاعی، جهت نمایش تمام‌قد رادیوگرافی‌های کشیده (از مفصل زانو تا مچ پا) بدون بریدگی و بدون حذفیات.
   - امکان سوئیچ سریع بین نماها و زوم دقیق روی خطوط شکستگی.

4. **پایداری موتور سه‌بعدی و وابستگی‌های پایتون:**
   - حل مشکل متدهای چرخش ۳۶۰ درجه سینمایی و ایمپورت‌های ماژول‌های مش استخوان.
