import datetime
from typing import Any, Dict, List, Optional

from sqlalchemy.orm import Session

from app.core.age_policy import AgeBandPolicy, StudentAgePolicy
from app.models.models import (
    ChildActivity,
    ChildContentApproval,
    ChildProfile,
    ChildQuizHistory,
    ContentItem,
)
from app.schemas.schemas import KidsAdventureOut, KidsAdventureStep, WhySeeingThisOut


class KidsRecommendationEngine:
    """
    Child-Centric Learning Balance Engine & Safe Content Recommender.
    Strictly enforces age-band bounds, approval status, safety score, and all parent controls
    (blocked categories, allowed categories, allowed content types, parent-approved-only).
    """

    DEFAULT_CATEGORIES = [
        "STEM", "Creativity", "World", "Life Skills", "Philosophy & Values", "World Traditions"
    ]

    @classmethod
    def _apply_child_safety_filters(cls, db: Session, query, child: ChildProfile, age: int):
        allowed_policy = StudentAgePolicy.get_allowed_content_policy(age)
        min_safety = allowed_policy.get("min_safety_score", 90)

        query = query.filter(
            ContentItem.is_approved == True,
            ContentItem.safety_score.isnot(None),
            ContentItem.safety_score >= min_safety,
            ContentItem.age_min.isnot(None),
            ContentItem.age_max.isnot(None),
            ContentItem.age_min <= age,
            ContentItem.age_max >= age,
        )

        blocked_ids = [
            apprv.content_item_id
            for apprv in db.query(ChildContentApproval).filter(
                ChildContentApproval.child_profile_id == child.id,
                ChildContentApproval.status == "BLOCKED",
            ).all()
        ]
        if blocked_ids:
            query = query.filter(~ContentItem.id.in_(blocked_ids))

        if child.parent_approved_only:
            approved_ids = [
                apprv.content_item_id
                for apprv in db.query(ChildContentApproval).filter(
                    ChildContentApproval.child_profile_id == child.id,
                    ChildContentApproval.status == "APPROVED",
                ).all()
            ]
            if not approved_ids:
                return query.filter(ContentItem.id == None)
            query = query.filter(ContentItem.id.in_(approved_ids))

        allowed_cats = child.allowed_categories or cls.DEFAULT_CATEGORIES
        blocked_cats = child.blocked_categories or []
        effective_cats = [c for c in allowed_cats if c not in blocked_cats]
        if effective_cats:
            query = query.filter(ContentItem.content_category.in_(effective_cats))
        else:
            return query.filter(ContentItem.id == None)

        if child.allowed_content_types:
            query = query.filter(ContentItem.type.in_(child.allowed_content_types))

        return query

    @classmethod
    def get_balanced_kids_feed(
        cls,
        db: Session,
        child_id: str,
        limit: int = 6,
    ) -> Dict[str, Any]:
        child = db.query(ChildProfile).filter(ChildProfile.id == child_id).first()
        if not child:
            return {"items": [], "child_name": "Explorer", "total": 0}

        age = AgeBandPolicy.calculate_age(child.date_of_birth)
        band_info = AgeBandPolicy.get_age_band_info(age)

        base_query = cls._apply_child_safety_filters(db, db.query(ContentItem), child, age)

        # Primary: cartoon-first / lower-grade content
        all_candidates = base_query.filter(
            (ContentItem.is_cartoon == True) | (ContentItem.grade_level <= 5)
        ).all()

        # Fallback: broaden only WITHIN the exact same safety & parent control filters
        if len(all_candidates) < limit:
            fallback = base_query.limit(limit * 2).all()
            all_candidates = list({c.id: c for c in (all_candidates + fallback)}.values())

        recent_acts = db.query(ChildActivity).filter(
            ChildActivity.child_profile_id == child_id
        ).order_by(ChildActivity.created_at.desc()).limit(5).all()

        recent_categories = [
            act.content_item.content_category
            for act in recent_acts
            if act.content_item and act.content_item.content_category
        ]

        buckets: Dict[str, List[ContentItem]] = {}
        for c in all_candidates:
            cat = c.content_category or "STEM"
            buckets.setdefault(cat, []).append(c)

        preferred_balance = ["Life Skills", "Creativity", "STEM", "World Traditions", "Philosophy & Values", "World"]
        if recent_categories and recent_categories[0] == "STEM":
            preferred_balance = ["Creativity", "Life Skills", "World Traditions", "STEM", "World"]

        selected_items = []
        while len(selected_items) < limit and any(len(b) > 0 for b in buckets.values()):
            added_in_round = False
            for cat in preferred_balance:
                if cat in buckets and len(buckets[cat]) > 0:
                    selected_items.append(buckets[cat].pop(0))
                    added_in_round = True
                    if len(selected_items) >= limit:
                        break
            if not added_in_round:
                for b in buckets.values():
                    if b:
                        selected_items.append(b.pop(0))
                        break

        formatted = []
        for item in selected_items:
            reasons = cls.generate_reasons(child, item, age, recent_categories)
            formatted.append({
                "id": item.id,
                "title": item.title,
                "description": item.description,
                "category": item.content_category or "STEM",
                "subcategory": item.subcategory or item.topic,
                "type": item.type,
                "duration_minutes": item.duration_minutes or 5,
                "duration_label": f"{item.duration_minutes or 5} min cartoon" if item.is_cartoon else f"{item.duration_minutes or 5} min activity",
                "is_cartoon": bool(item.is_cartoon),
                "mascot_character": item.mascot_character or "Sparky the Fox",
                "interactive": bool(item.interactive_payload),
                "interactive_payload": item.interactive_payload,
                "language": item.language or "en",
                "safety_score": item.safety_score,
                "thumbnail_icon": cls.get_category_icon(item.content_category),
                "why_am_i_seeing_this": reasons,
            })

        return {
            "child_id": child.id,
            "child_name": child.name,
            "age": age,
            "age_band": band_info["name"],
            "mascot": child.avatar_mascot or "space_explorer",
            "stars_count": child.stars_count or 0,
            "items": formatted,
            "total": len(formatted),
        }

    @classmethod
    def get_today_adventure(cls, db: Session, child_id: str) -> KidsAdventureOut:
        """
        Builds 'Today's Adventure' strictly from the child's actual progress and
        parent-filtered, age-appropriate curriculum items (never static completed steps).
        """
        child = db.query(ChildProfile).filter(ChildProfile.id == child_id).first()
        if not child:
            return KidsAdventureOut(
                adventure_id="adv-empty",
                theme_title="Your Learning Adventure",
                mascot_name="Sparky the Fox",
                mascot_avatar="🦊",
                greeting="Welcome, Explorer!",
                steps=[],
                total_stars_available=0,
                progress_percentage=0,
            )

        age = AgeBandPolicy.calculate_age(child.date_of_birth)
        name = child.name

        filtered_q = cls._apply_child_safety_filters(db, db.query(ContentItem), child, age)
        featured_item = filtered_q.filter(ContentItem.is_cartoon == True).first() or filtered_q.first()
        interactive_item = filtered_q.filter(ContentItem.interactive_payload.isnot(None)).first() or featured_item

        # Real progress today from ChildActivity & ChildQuizHistory
        today_start = datetime.datetime.now(datetime.timezone.utc).replace(hour=0, minute=0, second=0, microsecond=0)
        activities_today = db.query(ChildActivity).filter(
            ChildActivity.child_profile_id == child.id,
            ChildActivity.created_at >= today_start,
        ).all()
        quizzes_today = db.query(ChildQuizHistory).filter(
            ChildQuizHistory.child_profile_id == child.id,
            ChildQuizHistory.completed_at >= today_start,
        ).count()

        watched_done = any(a.activity_type in ("video", "story", "cartoon") and a.completed for a in activities_today)
        concept_done = any(a.completed for a in activities_today)
        interactive_done = any(a.activity_type in ("interactive", "interactive_choice", "game") and a.completed for a in activities_today)
        quiz_done = quizzes_today > 0
        all_done = watched_done and interactive_done and quiz_done

        def _step_status(done: bool, prev_done: bool) -> str:
            if done:
                return "completed"
            return "active" if prev_done else "locked"

        steps = [
            KidsAdventureStep(
                step_number=1,
                step_type="watch_cartoon",
                title=featured_item.title if featured_item else "Explore a Story Lesson",
                description="Watch a vetted, age-appropriate lesson selected for your profile.",
                icon="🎬",
                status=_step_status(watched_done, True),
                content_item_id=featured_item.id if featured_item else None,
                duration_label=f"{featured_item.duration_minutes if featured_item else 3} mins",
            ),
            KidsAdventureStep(
                step_number=2,
                step_type="understand_concept",
                title="Discover the Core Concept",
                description="Review the key idea behind today's lesson.",
                icon="🧠",
                status=_step_status(concept_done, watched_done),
                content_item_id=featured_item.id if featured_item else None,
                duration_label="2 mins",
            ),
            KidsAdventureStep(
                step_number=3,
                step_type="interactive_activity",
                title=interactive_item.title if interactive_item else "Interactive Choice Game",
                description="Try a hands-on activity to practice making thoughtful choices.",
                icon="💰",
                status=_step_status(interactive_done, concept_done),
                content_item_id=interactive_item.id if interactive_item else None,
                duration_label="4 mins",
            ),
            KidsAdventureStep(
                step_number=4,
                step_type="mini_quiz",
                title="Mini Quiz Challenge",
                description="Answer a friendly quiz to check what you discovered!",
                icon="❓",
                status=_step_status(quiz_done, interactive_done),
                duration_label="2 mins",
            ),
            KidsAdventureStep(
                step_number=5,
                step_type="earn_badge",
                title="Claim Your Star Badge",
                description="Complete the steps above to unlock today's curiosity badge!",
                icon="🏆",
                status="completed" if all_done else "locked",
                duration_label="Reward",
            ),
        ]

        done_count = sum(1 for s in steps if s.status == "completed")
        progress_pct = int(round((done_count / len(steps)) * 100))

        return KidsAdventureOut(
            adventure_id=f"adv-{datetime.date.today().isoformat()}",
            theme_title="Today's Learning Adventure",
            mascot_name="Sparky the Fox",
            mascot_avatar="🦊",
            greeting=f"Hello, {name}! Ready for today's learning mission?",
            steps=steps,
            total_stars_available=15,
            progress_percentage=progress_pct,
        )

    @classmethod
    def get_why_seeing_this(cls, db: Session, child_id: str, content_id: str) -> WhySeeingThisOut:
        """Explains transparently to parents why a specific content item was recommended."""
        child = db.query(ChildProfile).filter(ChildProfile.id == child_id).first()
        item = db.query(ContentItem).filter(ContentItem.id == content_id).first()

        if not child or not item:
            return WhySeeingThisOut(
                content_id=content_id,
                title="Educational Content",
                category="STEM",
                reasons=["General curriculum alignment"],
                age_match="Matches child age",
                parent_allowed=False,
                learning_balance_note="Balanced curriculum distribution",
            )

        age = AgeBandPolicy.calculate_age(child.date_of_birth)
        reasons = cls.generate_reasons(child, item, age, [])
        blocked_cats = child.blocked_categories or []
        cat = item.content_category or "STEM"
        allowed_cats = child.allowed_categories or cls.DEFAULT_CATEGORIES

        return WhySeeingThisOut(
            content_id=item.id,
            title=item.title,
            category=cat,
            reasons=reasons,
            age_match=f"Designed for age {age} (Band: {item.age_min}–{item.age_max} years)",
            parent_allowed=(cat in allowed_cats and cat not in blocked_cats),
            learning_balance_note="Promotes a healthy mix of STEM, Creative Arts, and Life Skills without repetitive binge patterns.",
        )

    @staticmethod
    def generate_reasons(child: ChildProfile, item: ContentItem, age: int, recent_cats: List[str]) -> List[str]:
        reasons = []
        if item.content_category in (child.interests or []):
            reasons.append(f"Matches {child.name}'s interest in {item.content_category}.")
        elif item.topic in (child.interests or []):
            reasons.append(f"Explores topic '{item.topic}' selected in profile interests.")

        reasons.append(f"Developmentally calibrated for {age}-year-olds ({AgeBandPolicy.get_age_band(age)}).")
        reasons.append(f"Category '{item.content_category or 'STEM'}' is approved by parent content controls.")

        if item.is_cartoon:
            reasons.append("Presented in a cartoon-first format with friendly character narration.")
        if item.interactive_payload:
            reasons.append("Includes decision-based interactive choices to foster active problem-solving.")

        return reasons

    @staticmethod
    def get_category_icon(category: Optional[str]) -> str:
        icons = {
            "STEM": "🔬",
            "Science": "🧪",
            "Space": "🚀",
            "Creativity": "🎨",
            "World": "🌍",
            "Life Skills": "💰",
            "Philosophy & Values": "🧠",
            "World Traditions": "🪷",
            "Animals": "🐾",
            "Nature": "🌱",
        }
        return icons.get(category, "⭐")
