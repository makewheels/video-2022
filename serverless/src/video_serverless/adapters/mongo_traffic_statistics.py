class MongoTrafficReads:
    def __init__(self, database_provider):
        self.database_provider = database_provider

    def video_bytes(self, video_id):
        # The untyped Java aggregation groups on literal "id". Normal logs only have "_id".
        pipeline = [{"$match": {"videoId": video_id}},
                    {"$group": {"_id": "$id", "sum": {"$sum": "$size"}}}, {"$limit": 1}]
        with self.database_provider().fileAccessLog.aggregate(pipeline) as cursor:
            return next(cursor, {"sum": 0})["sum"]

    def daily_bytes(self, start, end, skip, limit):
        day = {"$dateToString": {"format": "%Y-%m-%d", "date": "$createTime", "timezone": "UTC"}}
        pipeline = [{"$match": {"createTime": {"$gte": start, "$lte": end}}},
                    {"$group": {"_id": day, "bytes": {"$sum": "$size"}}},
                    {"$sort": {"_id": 1}}, {"$skip": skip}, {"$limit": limit}]
        with self.database_provider().fileAccessLog.aggregate(pipeline) as cursor:
            return [(row["_id"], row["bytes"]) for row in cursor]
