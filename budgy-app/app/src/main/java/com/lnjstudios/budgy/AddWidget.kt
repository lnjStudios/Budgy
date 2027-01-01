package com.lnjstudios.budgy

import android.app.PendingIntent
import android.appwidget.AppWidgetManager
import android.appwidget.AppWidgetProvider
import android.content.Context
import android.widget.RemoteViews

/** The home-screen button: an empty form, for cash. */
class AddWidget : AppWidgetProvider() {
    override fun onUpdate(context: Context, manager: AppWidgetManager, ids: IntArray) {
        val views = RemoteViews(context.packageName, R.layout.add_widget)
        views.setOnClickPendingIntent(R.id.add, PendingIntent.getActivity(context, 1, FormActivity.intent(context), PendingIntent.FLAG_IMMUTABLE))
        manager.updateAppWidget(ids, views)
    }
}
